"""
Sonidata — receptor TEMPO REAL (loopback via soundcard).
Thread de recording separada do processing — sem data discontinuity.

Uso:
  python receiver.py --list
  python receiver.py
  python receiver.py --speaker "Headphones"
  python receiver.py --mic
  python receiver.py --out pasta
"""
import argparse
import os
import queue
import threading
import time
import numpy as np
import soundcard as sc
import modem

SR          = modem.SAMPLE_RATE
DETECT_BLOCK = SR // 100        # 10ms por bloco de deteccao
BLOCK        = modem.SYMBOL_LEN
SYNC_THRESH  = 5e-3
SILENCE_RMS  = 5e-3
SILENCE_BLOCKS = 8
SYNC_CONFIRM   = 2
MAX_FRAME_SEC  = 600

_MAGIC = [
    (b'\xff\xd8\xff',       '.jpg'),
    (b'\x89PNG\r\n\x1a\n', '.png'),
    (b'GIF8',               '.gif'),
    (b'%PDF',               '.pdf'),
    (b'PK\x03\x04',        '.zip'),
    (b'PK\x05\x06',        '.zip'),
    (b'\x1f\x8b',          '.gz'),
    (b'BM',                 '.bmp'),
    (b'ID3',                '.mp3'),
    (b'\xff\xfb',           '.mp3'),
    (b'RIFF',               '.wav'),
]

def _detect_ext(data):
    for magic, ext in _MAGIC:
        if data[:len(magic)] == magic:
            return ext
    try:
        data[:512].decode('utf-8')
        return '.txt'
    except Exception:
        return '.bin'


def list_devices():
    print("== ALTO-FALANTES (loopback) ==")
    for s in sc.all_speakers():
        print(f"  {s.name}")
    print("\n== MICROFONES ==")
    for m in sc.all_microphones(include_loopback=True):
        print(f"  {m.name}")


def get_recorder_source(args):
    if args.mic:
        return sc.default_microphone(), "microfone"
    if args.speaker:
        spk = next((s for s in sc.all_speakers() if args.speaker.lower() in s.name.lower()), None)
        if spk is None:
            raise SystemExit(f"alto-falante '{args.speaker}' nao encontrado (use --list)")
    else:
        spk = sc.default_speaker()
    mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
    return mic, f"loopback de '{spk.name}'"


def _recording_thread(recorder, audio_q, stop_evt):
    """Thread dedicada: so grava, nunca processa. Nunca perde amostras."""
    while not stop_evt.is_set():
        try:
            data = recorder.record(numframes=DETECT_BLOCK)
            block = np.asarray(data).reshape(-1).astype(np.float32)
            audio_q.put_nowait(block)
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--speaker", default=None)
    ap.add_argument("--mic", action="store_true")
    ap.add_argument("--out", default=os.path.join(os.getcwd(), "recebidos"))
    ap.add_argument("--discord", action="store_true", help="modo Discord: 20ms/simbolo + RS maior")
    args = ap.parse_args()

    if args.list:
        list_devices()
        return

    if args.discord:
        modem.configure("discord")

    os.makedirs(args.out, exist_ok=True)
    source, mode = get_recorder_source(args)
    print(f"Capturando: {mode}  SR={SR}")
    print(f"Salvando em: {args.out}")
    print("Escutando... (Ctrl+C pra sair)\n", flush=True)

    audio_q  = queue.Queue(maxsize=SR * 10 // DETECT_BLOCK)  # ~10s de buffer
    stop_evt = threading.Event()

    capturing   = False
    buf         = []
    silence_count = 0
    sync_run    = 0
    frame_idx   = 0
    started_at  = 0.0
    silence_needed = SILENCE_BLOCKS * max(1, BLOCK // DETECT_BLOCK)

    with source.recorder(samplerate=SR, channels=1, blocksize=SR * 2) as rec:
        t = threading.Thread(target=_recording_thread, args=(rec, audio_q, stop_evt), daemon=True)
        t.start()
        try:
            while True:
                try:
                    block = audio_q.get(timeout=1.0)
                except queue.Empty:
                    continue

                rms    = float(np.sqrt(np.mean(block ** 2)))
                p_sync = modem._goertzel_power(block.astype(np.float64), modem.SYNC_FREQ)

                if not capturing:
                    if p_sync > SYNC_THRESH and rms > SILENCE_RMS:
                        sync_run += 1
                    else:
                        sync_run = 0
                    if sync_run >= SYNC_CONFIRM * max(1, BLOCK // DETECT_BLOCK):
                        capturing   = True
                        buf         = [block]
                        silence_count = 0
                        sync_run    = 0
                        started_at  = time.time()
                        print(">> frame detectado, capturando...", flush=True)
                else:
                    buf.append(block)
                    silence_count = silence_count + 1 if rms < SILENCE_RMS else 0
                    elapsed = time.time() - started_at
                    captured_kb = sum(b.nbytes for b in buf) / 1024
                    print(f"\r   capturando... {elapsed:.0f}s  {captured_kb:.1f} KB no buffer  ", end="", flush=True)
                    too_long = elapsed > MAX_FRAME_SEC

                    if silence_count >= silence_needed or too_long:
                        print()  # nova linha apos progress
                        signal    = np.concatenate(buf).astype(np.float32)
                        capturing = False
                        buf       = []
                        secs      = len(signal) / SR
                        try:
                            out = modem.decode(signal)
                            frame_idx += 1
                            ext  = _detect_ext(out)
                            path = os.path.join(args.out, f"frame_{frame_idx:03d}{ext}")
                            with open(path, "wb") as f:
                                f.write(out)
                            preview = ""
                            try:
                                preview = " | " + out[:60].decode("utf-8")
                            except Exception:
                                pass
                            print(f"<< OK: {len(out)} bytes em {secs:.1f}s -> {path}{preview}\n", flush=True)
                        except Exception as e:
                            print(f"<< FALHOU ({secs:.1f}s): {e}\n", flush=True)
        except KeyboardInterrupt:
            print("\nencerrado.")
        finally:
            stop_evt.set()


if __name__ == "__main__":
    main()
