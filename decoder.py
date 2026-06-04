"""
Sonidata — decodifica WAV e salva arquivo recuperado.

Uso:
  python decoder.py out.wav                    salva como "recuperado.bin"
  python decoder.py out.wav --out arquivo.txt  salva com nome especifico
  python decoder.py out.wav --out pasta/       salva dentro da pasta
"""
import argparse
import os
import sys
import modem


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wav", help="WAV gerado pelo sender.py")
    ap.add_argument("--out", default="recuperado.bin", help="caminho de saida")
    args = ap.parse_args()

    if not os.path.isfile(args.wav):
        print(f"arquivo nao encontrado: {args.wav}")
        sys.exit(1)

    out_path = args.out
    if os.path.isdir(out_path):
        out_path = os.path.join(out_path, "recuperado.bin")

    print(f"Lendo: {args.wav}")
    sig = modem.load_wav(args.wav)

    try:
        data = modem.decode(sig)
    except Exception as e:
        print(f"FALHOU: {e}")
        sys.exit(1)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(data)

    preview = ""
    try:
        preview = " | " + data[:80].decode("utf-8")
    except Exception:
        pass

    print(f"OK: {len(data)} bytes -> {out_path}{preview}")


if __name__ == "__main__":
    main()
