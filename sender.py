"""
Sonidata — emissor TEMPO REAL.
Codifica um arquivo e TOCA o audio na hora, com barra de progresso e ETA.

Uso:
  python sender.py arquivo.txt
  python sender.py arquivo.txt --device 11
  python sender.py arquivo.txt --save out.wav
  python sender.py --list
"""
import argparse
import os
import sys
import time
import threading
import numpy as np
import sounddevice as sd
import modem


def _progress_loop(total_secs, stop_evt):
    bar_w   = 30
    start   = time.time()
    while not stop_evt.is_set():
        elapsed = time.time() - start
        frac    = min(elapsed / total_secs, 1.0)
        filled  = int(bar_w * frac)
        bar     = "#" * filled + "-" * (bar_w - filled)
        pct     = frac * 100
        eta     = total_secs - elapsed
        if eta > 0:
            eta_str = f"ETA {eta:4.0f}s"
        else:
            eta_str = "concluido"
        print(f"\r[{bar}] {pct:5.1f}%  {elapsed:5.0f}s/{total_secs:.0f}s  {eta_str}  ", end="", flush=True)
        if frac >= 1.0:
            break
        stop_evt.wait(0.5)
    print()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?")
    ap.add_argument("--device", type=int, default=None)
    ap.add_argument("--save", default=None)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--discord", action="store_true", help="modo Discord: 20ms/simbolo + RS maior")
    args = ap.parse_args()

    if args.list:
        print(sd.query_devices())
        return
    if not args.file:
        print("informe um arquivo. use --list pra ver dispositivos.")
        sys.exit(1)

    if args.discord:
        modem.configure("discord")

    with open(args.file, "rb") as f:
        data = f.read()

    modo = "discord (20ms+RS48)" if args.discord else "normal (10ms+RS32)"
    print(f"Codificando {os.path.basename(args.file)} ({len(data)} bytes) [{modo}]...", flush=True)
    sig  = modem.encode(data)
    secs = len(sig) / modem.SAMPLE_RATE

    if args.save:
        modem.save_wav(args.save, sig)
        print(f"WAV salvo: {args.save}")

    dev  = args.device
    name = sd.query_devices(dev)["name"] if dev is not None else "saida padrao"
    rate_bs = len(data) / secs
    print(f"Duracao: {secs:.1f}s  Taxa: {rate_bs:.1f} B/s  Device: {name}")

    stop_evt = threading.Event()
    t = threading.Thread(target=_progress_loop, args=(secs, stop_evt), daemon=True)
    t.start()

    sd.play(sig, samplerate=modem.SAMPLE_RATE, device=dev)
    sd.wait()

    stop_evt.set()
    t.join()
    print("Envio concluido.")


if __name__ == "__main__":
    main()
