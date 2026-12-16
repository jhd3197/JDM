//! Integer arithmetic coder. Renormalize at half and quarter boundaries.
use anyhow::{ensure, Result};

const HALF: u64 = 1 << 31;
const Q: u64 = HALF / 2;
const MAX: u64 = 2 * HALF - 1;

struct Interval {
    lo: u64,
    hi: u64,
}
impl Interval {
    fn new() -> Self {
        Self { lo: 0, hi: MAX }
    }
    fn update(&mut self, start: u64, end: u64, total: u64) {
        let size = self.hi - self.lo + 1;
        self.hi = self.lo + size * end / total - 1;
        self.lo += size * start / total;
    }
    fn normalize(&mut self) -> Option<u64> {
        let sub = if self.hi < HALF {
            0
        } else if self.lo >= HALF {
            HALF
        } else if self.lo >= Q && self.hi < 3 * Q {
            Q
        } else {
            return None;
        };
        self.lo = 2 * (self.lo - sub);
        self.hi = 2 * (self.hi - sub) + 1;
        Some(sub)
    }
}
pub struct Encoder {
    range: Interval,
    pending: usize,
    bits: usize,
    data: Vec<u8>,
}
impl Encoder {
    pub fn new() -> Self {
        Self {
            range: Interval::new(),
            pending: 0,
            bits: 0,
            data: vec![],
        }
    }
    fn bit(&mut self, b: u8) {
        if self.bits % 8 == 0 {
            self.data.push(0)
        }
        *self.data.last_mut().unwrap() |= b << (7 - self.bits % 8);
        self.bits += 1;
    }
    fn flush(&mut self, b: u8) {
        self.bit(b);
        for _ in 0..self.pending {
            self.bit(b ^ 1)
        }
        self.pending = 0;
    }
    pub fn put(&mut self, cdf: &[u64], index: usize) {
        self.range
            .update(cdf[index], cdf[index + 1], *cdf.last().unwrap());
        while let Some(sub) = self.range.normalize() {
            if sub == Q {
                self.pending += 1
            } else {
                self.flush((sub == HALF) as u8)
            }
        }
    }
    pub fn finish(mut self) -> Vec<u8> {
        self.pending += 1;
        self.flush((self.range.lo >= Q) as u8);
        self.data
    }
}

pub struct Decoder<'a> {
    range: Interval,
    value: u64,
    bits: usize,
    data: &'a [u8],
}
impl<'a> Decoder<'a> {
    pub fn new(data: &'a [u8]) -> Self {
        let mut r = Self {
            range: Interval::new(),
            value: 0,
            bits: 0,
            data,
        };
        for _ in 0..32 {
            r.read()
        }
        r
    }
    fn read(&mut self) {
        let bit = self.data.get(self.bits / 8).copied().unwrap_or(0) >> (7 - self.bits % 8) & 1;
        self.bits += 1;
        self.value = self.value * 2 + bit as u64;
    }
    pub fn get(&mut self, cdf: &[u64]) -> Result<usize> {
        ensure!(
            cdf.len() > 1 && self.bits <= self.data.len() * 8 + 32,
            "invalid move stream"
        );
        let total = *cdf.last().unwrap();
        let slot =
            ((self.value - self.range.lo + 1) * total - 1) / (self.range.hi - self.range.lo + 1);
        let i = cdf.partition_point(|&v| v <= slot) - 1;
        self.range.update(cdf[i], cdf[i + 1], total);
        while let Some(sub) = self.range.normalize() {
            self.value -= sub;
            self.read();
        }
        Ok(i)
    }
}

#[test]
fn skewed_and_forced() {
    let mut encoder = Encoder::new();
    let dist = [0, 1, 250000, 250001];
    for i in 0..10000 {
        encoder.put(&[0, 1], 0);
        encoder.put(&dist, i % 3)
    }
    let data = encoder.finish();
    let mut decoder = Decoder::new(&data);
    for i in 0..10000 {
        assert_eq!(decoder.get(&[0, 1]).unwrap(), 0);
        assert_eq!(decoder.get(&dist).unwrap(), i % 3)
    }
}
