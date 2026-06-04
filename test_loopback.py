"""Teste loopback: bytes -> audio -> bytes. Valida o modem sem Discord."""
import os
import numpy as np
import modem

def test_roundtrip(data, name):
    sig = modem.encode(data)
    out = modem.decode(sig)
    ok = out == data
    secs = len(sig) / modem.SAMPLE_RATE
    print(f"[{name}] {len(data)} bytes -> {secs:.1f}s audio -> {'OK' if ok else 'FALHOU'}")
    return ok

def test_with_noise(data, name, noise_amp):
    sig = modem.encode(data)
    rng = np.random.default_rng(42)
    noisy = sig + rng.normal(0, noise_amp, len(sig)).astype(np.float32)
    try:
        out = modem.decode(noisy)
        ok = out == data
    except Exception as e:
        ok = False
        print(f"  ({e})")
    print(f"[{name}] ruido={noise_amp} -> {'OK' if ok else 'FALHOU'}")
    return ok

if __name__ == "__main__":
    results = []
    results.append(test_roundtrip(b"Ola mundo! Teste sonidata 123.", "texto curto"))
    results.append(test_roundtrip(os.urandom(500), "binario 500B"))
    results.append(test_roundtrip(b"A" * 1000, "repetido 1KB"))
    results.append(test_with_noise(b"Mensagem com ruido AWGN aqui.", "ruido leve", 0.02))
    results.append(test_with_noise(b"Mensagem com ruido AWGN aqui.", "ruido medio", 0.08))
    print("\nRESULTADO:", "TODOS OK" if all(results) else "ALGUNS FALHARAM")
