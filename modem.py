"""
Sonidata modem — 4-band 8-FSK + Reed-Solomon.

Pipeline:
  bytes -> RS(255,223) -> bitstream -> grupos 12 bits -> 4 tons simultaneos -> PCM
  PCM   -> sync -> Goertzel x4 bandas -> bits -> bytes -> RS decode -> bytes

4 bandas × 8 tons (3 bits/banda) = 12 bits por simbolo.
150 Hz de espacamento intra-banda (comprovado estavel) e 150 Hz de gap entre bandas.
10ms por simbolo: 1200 bits/s = 150 B/s.
"""

import struct
import zlib
import numpy as np
from reedsolo import RSCodec, ReedSolomonError

# ------------------------- parametros do modem -------------------------
SAMPLE_RATE = 48000

# Modos disponiveis:
#   normal  — 10ms/simbolo, RS(255,223), rapido, bom pra loopback
#   discord — 20ms/simbolo, RS(255,207), alinhado com frame Opus, mais robusto
_MODES = {
    "normal":  dict(symbol_ms=10,  rs_nsym=32, rs_data=223),
    "discord": dict(symbol_ms=20,  rs_nsym=48, rs_data=207),
}

SYMBOL_MS   = 10
SYMBOL_LEN  = SAMPLE_RATE * SYMBOL_MS // 1000
RS_NSYM     = 32
RS_BLOCK    = 223
_rs         = RSCodec(RS_NSYM)

TONES_PER_BAND  = 8
BITS_PER_BAND   = 3
N_BANDS         = 4
BITS_PER_SYMBOL = N_BANDS * BITS_PER_BAND   # 12
BAND_STEP = 150
BAND_GAP  = 150

BANDS = [
    [600  + i * BAND_STEP for i in range(TONES_PER_BAND)],
    [1800 + i * BAND_STEP for i in range(TONES_PER_BAND)],
    [3000 + i * BAND_STEP for i in range(TONES_PER_BAND)],
    [4200 + i * BAND_STEP for i in range(TONES_PER_BAND)],
]
SYNC_FREQ        = 5500
PREAMBLE_SYMBOLS = 12
AMPLITUDE        = 0.25


def configure(mode: str = "normal"):
    """Reconfigura o modem. Chame antes de encode/decode. Modes: 'normal', 'discord'."""
    global SYMBOL_MS, SYMBOL_LEN, RS_NSYM, RS_BLOCK, _rs
    global _BAND_BINS, _SYNC_BIN, _REF_BINS
    cfg = _MODES.get(mode)
    if cfg is None:
        raise ValueError(f"modo desconhecido '{mode}'. Use: {list(_MODES)}")
    SYMBOL_MS  = cfg["symbol_ms"]
    SYMBOL_LEN = SAMPLE_RATE * SYMBOL_MS // 1000
    RS_NSYM    = cfg["rs_nsym"]
    RS_BLOCK   = cfg["rs_data"]
    _rs        = RSCodec(RS_NSYM)
    _BAND_BINS = [[round(f * SYMBOL_LEN / SAMPLE_RATE) for f in band] for band in BANDS]
    _SYNC_BIN  = round(SYNC_FREQ * SYMBOL_LEN / SAMPLE_RATE)
    _REF_BINS  = [_BAND_BINS[0][0], _BAND_BINS[1][4], _BAND_BINS[2][0], _BAND_BINS[3][4]]


# ------------------------- geracao de tons -------------------------
def _tone(freq, n_samples):
    t = np.arange(n_samples) / SAMPLE_RATE
    return AMPLITUDE * np.sin(2 * np.pi * freq * t)


# ------------------------- conversao bits <-> simbolos -------------------------
def _bytes_to_symbols(data: bytes):
    """bytes -> lista de tuplas (b0,b1,b2,b3), cada bi em 0..TONES_PER_BAND-1."""
    bits = []
    for b in data:
        for i in range(7, -1, -1):
            bits.append((b >> i) & 1)
    pad = (-len(bits)) % BITS_PER_SYMBOL
    bits.extend([0] * pad)
    mask = TONES_PER_BAND - 1
    symbols = []
    for i in range(0, len(bits), BITS_PER_SYMBOL):
        group = bits[i:i + BITS_PER_SYMBOL]
        band_syms = []
        for b in range(N_BANDS):
            val = 0
            for bit in group[b * BITS_PER_BAND:(b + 1) * BITS_PER_BAND]:
                val = (val << 1) | bit
            band_syms.append(val & mask)
        symbols.append(tuple(band_syms))
    return symbols


def _symbols_to_bytes(symbols):
    """lista de tuplas -> bytes (descarta bits de padding)."""
    bits = []
    for band_syms in symbols:
        for val in band_syms:
            for i in range(BITS_PER_BAND - 1, -1, -1):
                bits.append((val >> i) & 1)
    n_bytes = len(bits) // 8
    result = bytearray()
    for i in range(0, n_bytes * 8, 8):
        val = 0
        for b in bits[i:i + 8]:
            val = (val << 1) | b
        result.append(val)
    return bytes(result)


# ------------------------- ENCODE -------------------------
def encode(data: bytes) -> np.ndarray:
    crc = zlib.crc32(data) & 0xFFFFFFFF
    payload = struct.pack(">II", len(data), crc) + data

    encoded = bytearray()
    for i in range(0, len(payload), RS_BLOCK):
        chunk = payload[i:i + RS_BLOCK]
        encoded += _rs.encode(bytes(chunk))

    symbols = _bytes_to_symbols(bytes(encoded))

    parts = []
    sync_tone = _tone(SYNC_FREQ, SYMBOL_LEN)
    for _ in range(PREAMBLE_SYMBOLS):
        parts.append(sync_tone.copy())

    for band_syms in symbols:
        sym = sum(_tone(BANDS[b][band_syms[b]], SYMBOL_LEN) for b in range(N_BANDS))
        parts.append(sym)

    # silencio longo no fim: garante que receiver detecte fim do frame
    parts.append(np.zeros(SYMBOL_LEN * 30, dtype=np.float64))

    return np.concatenate(parts).astype(np.float32)


# ------------------------- FFT-based power (substitui Goertzel, 10-50x mais rapido) -------------------------

# bins pre-calculados pra cada frequencia (fixos enquanto SYMBOL_LEN nao muda)
_BAND_BINS  = [[round(f * SYMBOL_LEN / SAMPLE_RATE) for f in band] for band in BANDS]
_SYNC_BIN   = round(SYNC_FREQ * SYMBOL_LEN / SAMPLE_RATE)
_REF_BINS   = [_BAND_BINS[0][0], _BAND_BINS[1][4], _BAND_BINS[2][0], _BAND_BINS[3][4]]


def _fft_mag_sq(samples):
    """Uma FFT -> potencia em todos os bins. Numpy vetorizado."""
    return np.abs(np.fft.rfft(samples.astype(np.float64))) ** 2


def _goertzel_power(samples, freq):
    """Compatibilidade: potencia numa freq via FFT bin."""
    mag_sq = _fft_mag_sq(np.asarray(samples))
    k = round(freq * len(samples) / SAMPLE_RATE)
    k = min(k, len(mag_sq) - 1)
    return float(mag_sq[k])


def _detect_symbol(samples):
    """Detecta simbolo em todas as bandas com UMA FFT."""
    mag_sq = _fft_mag_sq(samples)
    return tuple(int(np.argmax(mag_sq[bins])) for bins in _BAND_BINS)


# ------------------------- sync -------------------------
def _find_payload_start(signal):
    win = SYMBOL_LEN
    hop = SYMBOL_LEN // 4
    sync_on = []
    i = 0
    while i + win <= len(signal):
        seg = signal[i:i + win]
        mag_sq = _fft_mag_sq(seg)
        p_sync = float(mag_sq[_SYNC_BIN])
        p_ref  = float(np.max(mag_sq[_REF_BINS]))
        sync_on.append((i, p_sync > p_ref * 2 and p_sync > 1e-3))
        i += hop

    last_sync_idx = None
    started = False
    for pos, on in sync_on:
        if on:
            started = True
            last_sync_idx = pos
        elif started:
            break
    if last_sync_idx is None:
        return None
    return last_sync_idx + win


# ------------------------- DECODE -------------------------
def decode(signal: np.ndarray) -> bytes:
    signal = np.asarray(signal, dtype=np.float64)

    start = _find_payload_start(signal)
    if start is None:
        raise ValueError("preambulo de sync nao encontrado no audio")

    symbols = []
    i = start
    while i + SYMBOL_LEN <= len(signal):
        seg = signal[i:i + SYMBOL_LEN]
        if np.sqrt(np.mean(seg ** 2)) < 0.15:
            break
        symbols.append(_detect_symbol(seg))
        i += SYMBOL_LEN

    raw = _symbols_to_bytes(symbols)

    decoded = bytearray()
    for j in range(0, len(raw), 255):
        block = raw[j:j + 255]
        if len(block) < RS_NSYM + 1:
            break
        try:
            dec, _, _ = _rs.decode(bytes(block))
            decoded += dec
        except ReedSolomonError as e:
            raise ValueError(f"bloco {j//255} irrecuperavel: {e}")

    if len(decoded) < 8:
        raise ValueError("dados decodificados curtos demais")
    size, expected_crc = struct.unpack(">II", bytes(decoded[:8]))
    body = bytes(decoded[8:8 + size])
    if len(body) != size:
        raise ValueError(f"tamanho incompleto: esperado {size}, obtido {len(body)}")
    actual_crc = zlib.crc32(body) & 0xFFFFFFFF
    if actual_crc != expected_crc:
        raise ValueError(f"CRC32 falhou: esperado {expected_crc:08x}, obtido {actual_crc:08x}")
    return body


# ------------------------- WAV helpers -------------------------
def save_wav(path, signal):
    import wave
    pcm16 = np.clip(signal, -1, 1)
    pcm16 = (pcm16 * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm16.tobytes())


def load_wav(path):
    import wave
    with wave.open(path, "rb") as w:
        n = w.getnframes()
        raw = w.readframes(n)
        ch = w.getnchannels()
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32767.0
    if ch > 1:
        data = data[::ch]
    return data
