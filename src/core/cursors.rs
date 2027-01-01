//! Xcursor 文件解析/生成（活的光标：多帧插值补间）。
//! 文件头 12B: magic "Xcur"(小端 0x72756358) / hdrlen=12 / ver=0x10000
//! chunk: type 4 / size 4 (0xFFFFFFFF 表示 subtype+version 扩展) / subtype 4 / version 4 / payload
//! type 0xFFFD0002 = IMAGE, subtype = nominal size
//! image: size 4 / type 4(2=FILE,1=MEMORY) / delay 4(u32 大端, ms<<16) / xhot 4 / yhot 4 / width 4 / height 4 / pixels ARGB32 LE
//! type 0xFFFE0001 = COMMENT, subtype 版本号 1，payload UTF-8
#[derive(Debug, Clone, PartialEq)]
pub struct Frame { pub delay_ms: f64, pub xhot: u32, pub yhot: u32, pub width: u32, pub height: u32, pub argb: Vec<u32> }
#[derive(Debug, Clone, PartialEq)]
pub struct Cursor { pub size: u32, pub comment: Option<String>, pub frames: Vec<Frame> }

const MAGIC: u32 = 0x7275_6358; // "Xcur" 小端

impl Frame {
    pub fn delay_u32(&self) -> u32 { ((self.delay_ms.max(0.0) * 65536.0 / 1000.0).round() as u64).min(u32::MAX as u64) as u32 }
    pub fn delay_from_code(code: u32) -> f64 { code as f64 * 1000.0 / 65536.0 }
}
pub fn parse(data: &[u8]) -> Result<Vec<Cursor>, String> {
    if data.len() < 12 { return Err("文件过短".into()); }
    let rd = |o: usize| -> u32 { u32::from_le_bytes(data[o..o + 4].try_into().unwrap()) };
    if rd(0) != MAGIC { return Err("不是 Xcursor 文件（magic 不匹配）".into()); }
    let hdrlen = rd(4) as usize;
    if hdrlen < 12 || hdrlen > data.len() { return Err("头部长度非法".into()); }
    if rd(8) != 0x0001_0000 { return Err("Xcursor 版本不支持".into()); }
    let mut off = hdrlen;
    let mut out: Vec<Cursor> = Vec::new();
    while off + 16 <= data.len() {
        let ty = rd(off); let mut size = rd(off + 4) as usize; let sub = rd(off + 8); let ver = rd(off + 12);
        let payload = off + 16;
        if ty == 0xFFFE0001 {
            let end = payload + size.min(data.len().saturating_sub(payload));
            let s = String::from_utf8_lossy(&data[payload..end]).trim_mods();
            if let Some(c) = out.last_mut() { if c.comment.is_none() { c.comment = Some(s); } }
        } else if ty == 0xFFFD0002 {
            if payload + 24 <= data.len() {
                let p = payload;
                let _isize = rd(p); let _itype = rd(p + 4); let dcode = rd(p + 8);
                let xhot = rd(p + 12); let yhot = rd(p + 16); let w = rd(p + 20);
                let need = (w as usize) * (w as usize);
                let px_start = p + 24;
                let mut argb: Vec<u32> = (0..need).map(|i| rd(px_start + i * 4)).collect();
                let h = if size >= 28 { rd(p + 24) } else { w };
                let _ = h;
                let fr = Frame { delay_ms: Frame::delay_from_code(dcode), xhot, yhot, width: w, height: w, argb };
                if let Some(c) = out.iter_mut().find(|c| c.size == sub) { c.frames.push(fr); }
                else { out.push(Cursor { size: sub, comment: None, frames: vec![fr] }); }
            }
        } else if ty == 0xFFFFFFFE { // DOWNLOAD_ONLY，跳过
        }
        let _ = ver;
        off = payload + size + ((-(size as i32)) & 3) as usize;
        if size == 0xFFFFFFFF { break; }
    }
    Ok(out)
}
trait T { fn trim_mods(&self) -> String; }
impl T for str { fn trim_mods(&self) -> String { self.trim_matches(|c: char| c == '\0' || c.is_whitespace()).to_string() } }

pub fn write(cur: &Cursor) -> Vec<u8> {
    let mut b = Vec::new();
    b.extend_from_slice(&MAGIC.to_le_bytes()); b.extend_from_slice(&12u32.to_le_bytes()); b.extend_from_slice(&0x0001_0000u32.to_le_bytes());
    if let Some(c) = &cur.comment {
        let s = c.as_bytes(); let pad = (4 - s.len() % 4) % 4;
        b.extend_from_slice(&0xFFFE0001u32.to_le_bytes()); b.extend_from_slice(&(s.len() + pad).to_le_bytes());
        b.extend_from_slice(&1u32.to_le_bytes()); b.extend_from_slice(&1u32.to_le_bytes()); b.extend_from_slice(s); b.extend(vec![0; pad]);
    }
    for f in &cur.frames {
        let n = f.argb.len();
        let chunksz = 24 + 4 + n * 4; // size字段 + image(不含size)
        b.extend_from_slice(&0xFFFD0002u32.to_le_bytes()); b.extend_from_slice(&(chunksz as u32).to_le_bytes());
        b.extend_from_slice(&cur.size.to_le_bytes()); b.extend_from_slice(&1u32.to_le_bytes());
        b.extend_from_slice(&(n as u32).to_le_bytes()); b.extend_from_slice(&2u32.to_le_bytes()); b.extend_from_slice(&f.delay_u32().to_le_bytes());
        b.extend_from_slice(&f.xhot.to_le_bytes()); b.extend_from_slice(&f.yhot.to_le_bytes());
        b.extend_from_slice(&f.width.to_le_bytes()); b.extend_from_slice(&f.height.to_le_bytes());
        for p in &f.argb { b.extend_from_slice(&p.to_le_bytes()); }
    }
    b
}

/// 活贝塞尔补间：在首尾帧之间按贝塞尔缓动生成中间帧（双线性 + alpha 交叉淡入淡出）
use crate::gui::bezier;
pub fn tween_frames(a: &Frame, bfr: &Frame, steps: usize, curve: &(f64, f64, f64, f64)) -> Vec<Frame> {
    if steps == 0 { return Vec::new(); }
    let w = a.width.max(bfr.width); let h = a.height.max(bfr.height);
    let at = |f: &Frame, x: f64, y: f64| -> [f64; 4] {
        let fx = x * (f.width - 1) as f64; let fy = y * (f.height - 1) as f64;
        let x0 = fx.floor() as usize; let y0 = fy.floor() as usize;
        let x1 = (x0 + 1).min(f.width as usize - 1); let y1 = (y0 + 1).min(f.height as usize - 1);
        let tx = fx - x0 as f64; let ty = fy - y0 as f64;
        let g = |xx: usize, yy: usize| -> [f64; 4] { let p = f.argb.get(yy * f.width as usize + xx).copied().unwrap_or(0);
            [((p >> 16) & 0xFF) as f64, ((p >> 8) & 0xFF) as f64, (p & 0xFF) as f64, ((p >> 24) & 0xFF) as f64] };
        let mut o = [0f64; 4];
        for k in 0..4 { o[k] = g(x0, y0)[k] * (1. - tx) * (1. - ty) + g(x1, y0)[k] * tx * (1. - ty) + g(x0, y1)[k] * (1. - tx) * ty + g(x1, y1)[k] * tx * ty; }
        o
    };
    let mut out = Vec::new();
    for i in 1..=steps {
        let t = i as f64 / (steps + 1) as f64;
        let k = crate::gui::bezier::ease(curve, t);
        let mut argb = Vec::with_capacity((w * h) as usize);
        for y in 0..h { for x in 0..w {
            let c1 = at(a, x as f64 / (w - 1).max(1) as f64, y as f64 / (h - 1).max(1) as f64);
            let c2 = at(bfr, x as f64 / (w - 1).max(1) as f64, y as f64 / (h - 1).max(1) as f64);
            let px: [u8; 4] = std::array::from_fn(|j| (c1[j] * (1. - k) + c2[j] * k).clamp(0., 255.) as u8);
            argb.push(u32::from_be_bytes(px));
        }}
        out.push(Frame { delay_ms: a.delay_ms + (bfr.delay_ms - a.delay_ms) * k, xhot: (a.xhot as f64 + (bfr.xhot as f64 - a.xhot as f64) * k) as u32,
            yhot: (a.yhot as f64 + (bfr.yhot as f64 - a.yhot as f64) * k) as u32, width: w, height: h, argb });
    }
    out
}
