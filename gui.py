"""
Sonidata GUI — interface grafica desktop (Tkinter).
Dois paineis: ENVIAR e RECEBER, lado a lado.
"""
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, scrolledtext, ttk

import numpy as np
import soundcard as sc
import sounddevice as sd

import modem

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recebidos")

_MAGIC = [
    (b'\xff\xd8\xff',       '.jpg'),
    (b'\x89PNG\r\n\x1a\n', '.png'),
    (b'GIF8',               '.gif'),
    (b'%PDF',               '.pdf'),
    (b'PK\x03\x04',        '.zip'),
    (b'\x1f\x8b',          '.gz'),
    (b'BM',                 '.bmp'),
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


class SonidataApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Sonidata")
        self.root.resizable(False, False)

        self._send_filepath = None
        self._recv_stop     = None
        self._send_q        = queue.Queue()
        self._recv_q        = queue.Queue()
        self._frame_idx     = 0

        self._build_ui()
        self._poll()

    # ------------------------------------------------------------------ UI build

    def _build_ui(self):
        pad = dict(padx=10, pady=6)

        # ---- modo no topo ----
        top = ttk.Frame(self.root, padding=(10, 8, 10, 0))
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(top, text="Modo:").pack(side="left")
        self.mode_var = tk.StringVar(value="normal")
        ttk.Radiobutton(top, text="Normal  (loopback)", variable=self.mode_var,
                        value="normal").pack(side="left", padx=6)
        ttk.Radiobutton(top, text="Discord  (Opus-safe)", variable=self.mode_var,
                        value="discord").pack(side="left", padx=6)

        # ---- paineis ----
        sf = ttk.LabelFrame(self.root, text=" ENVIAR ", padding=10)
        rf = ttk.LabelFrame(self.root, text=" RECEBER ", padding=10)
        sf.grid(row=1, column=0, **pad, sticky="nsew")
        rf.grid(row=1, column=1, **pad, sticky="nsew")

        self._build_send(sf)
        self._build_recv(rf)

    def _build_send(self, p):
        # arquivo
        ttk.Label(p, text="Arquivo:").grid(row=0, column=0, sticky="w")
        self._send_lbl = ttk.Label(p, text="nenhum arquivo", width=30,
                                   relief="sunken", padding=2, anchor="w")
        self._send_lbl.grid(row=0, column=1, padx=(4, 0))
        ttk.Button(p, text="...", width=3,
                   command=self._pick_file).grid(row=0, column=2, padx=(4, 0))

        # dispositivo de saida
        ttk.Label(p, text="Saida:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self._send_dev_var = tk.StringVar()
        self._send_dev_cb  = ttk.Combobox(p, textvariable=self._send_dev_var,
                                          width=30, state="readonly")
        self._send_dev_cb.grid(row=1, column=1, columnspan=2,
                               padx=(4, 0), pady=(8, 0))
        self._load_output_devs()

        # botao enviar
        self._send_btn = ttk.Button(p, text="Enviar", command=self._start_send)
        self._send_btn.grid(row=2, column=0, columnspan=3,
                            pady=(12, 4), sticky="ew")

        # barra de progresso
        self._send_bar = ttk.Progressbar(p, length=240, mode="determinate")
        self._send_bar.grid(row=3, column=0, columnspan=3, sticky="ew")

        # status
        self._send_status = tk.StringVar(value="aguardando...")
        ttk.Label(p, textvariable=self._send_status,
                  foreground="gray").grid(row=4, column=0, columnspan=3,
                                          pady=(4, 0), sticky="w")

    def _build_recv(self, p):
        # alto-falante para loopback
        ttk.Label(p, text="Alto-falante:").grid(row=0, column=0, sticky="w")
        self._recv_dev_var = tk.StringVar()
        self._recv_dev_cb  = ttk.Combobox(p, textvariable=self._recv_dev_var,
                                          width=30, state="readonly")
        self._recv_dev_cb.grid(row=0, column=1, padx=(4, 0))
        self._load_loopback_devs()

        # botao iniciar/parar
        self._recv_btn = ttk.Button(p, text="Iniciar", command=self._toggle_recv)
        self._recv_btn.grid(row=1, column=0, columnspan=2,
                            pady=(12, 4), sticky="ew")

        # indicador de estado
        self._recv_status = tk.StringVar(value="parado")
        self._recv_status_lbl = ttk.Label(p, textvariable=self._recv_status,
                                          foreground="gray")
        self._recv_status_lbl.grid(row=2, column=0, columnspan=2,
                                    sticky="w", pady=(0, 4))

        # log de arquivos recebidos
        ttk.Label(p, text="Arquivos recebidos:").grid(row=3, column=0,
                                                       columnspan=2, sticky="w")
        self._recv_log = scrolledtext.ScrolledText(p, width=36, height=9,
                                                    state="disabled",
                                                    font=("Consolas", 8))
        self._recv_log.grid(row=4, column=0, columnspan=2, pady=(4, 0))

        # botao abrir pasta
        ttk.Button(p, text="Abrir pasta recebidos",
                   command=self._open_recv_dir).grid(row=5, column=0,
                                                      columnspan=2,
                                                      pady=(6, 0), sticky="ew")

    # ------------------------------------------------------------------ dispositivos

    def _load_output_devs(self):
        devs = sd.query_devices()
        self._out_dev_ids = []
        names = []
        for i, d in enumerate(devs):
            if d["max_output_channels"] > 0:
                self._out_dev_ids.append(i)
                names.append(d["name"][:38])
        self._send_dev_cb["values"] = names
        if names:
            self._send_dev_cb.current(0)
            try:
                default = sd.query_devices(kind="output")["name"]
                for j, n in enumerate(names):
                    if default[:15] in n:
                        self._send_dev_cb.current(j)
                        break
            except Exception:
                pass

    def _load_loopback_devs(self):
        try:
            spks = sc.all_speakers()
            self._loopback_names = [s.name for s in spks]
            names = [s.name[:38] for s in spks]
        except Exception:
            self._loopback_names = []
            names = []
        self._recv_dev_cb["values"] = names
        if names:
            self._recv_dev_cb.current(0)

    # ------------------------------------------------------------------ enviar

    def _pick_file(self):
        path = filedialog.askopenfilename(title="Escolha o arquivo para enviar")
        if path:
            self._send_filepath = path
            name = os.path.basename(path)
            size = os.path.getsize(path)
            label = f"{name}  ({size // 1024} KB)" if size >= 1024 else f"{name}  ({size} B)"
            self._send_lbl.config(text=label)

    def _start_send(self):
        if not self._send_filepath:
            self._send_status.set("selecione um arquivo primeiro")
            return
        idx = self._send_dev_cb.current()
        dev = self._out_dev_ids[idx] if idx >= 0 else None
        mode = self.mode_var.get()
        self._send_btn.config(state="disabled")
        self._send_bar["value"] = 0
        self._send_status.set("codificando...")
        threading.Thread(target=self._send_worker,
                         args=(self._send_filepath, dev, mode),
                         daemon=True).start()

    def _send_worker(self, filepath, dev, mode):
        try:
            modem.configure(mode)
            with open(filepath, "rb") as f:
                data = f.read()
            sig        = modem.encode(data)
            total_secs = len(sig) / modem.SAMPLE_RATE
            rate       = len(data) / total_secs
            self._send_q.put(("status", f"{rate:.0f} B/s  |  duracao {total_secs:.0f}s"))

            sd.play(sig, samplerate=modem.SAMPLE_RATE, device=dev)
            start = time.time()
            while True:
                elapsed = time.time() - start
                frac    = min(elapsed / total_secs, 1.0)
                eta     = max(0.0, total_secs - elapsed)
                self._send_q.put(("progress", frac))
                self._send_q.put(("status",
                    f"{frac*100:.0f}%  |  ETA {eta:.0f}s  |  {rate:.0f} B/s"))
                if frac >= 1.0:
                    break
                time.sleep(0.3)
            sd.wait()
            self._send_q.put(("done", None))
        except Exception as e:
            self._send_q.put(("error", str(e)))

    # ------------------------------------------------------------------ receber

    def _toggle_recv(self):
        if self._recv_stop is None:
            self._start_recv()
        else:
            self._stop_recv()

    def _start_recv(self):
        idx = self._recv_dev_cb.current()
        if idx < 0 or not self._loopback_names:
            self._set_recv_status("selecione um dispositivo", "red")
            return
        spk_name = self._loopback_names[idx]
        mode     = self.mode_var.get()
        os.makedirs(OUT_DIR, exist_ok=True)
        self._recv_stop = threading.Event()
        self._recv_btn.config(text="Parar")
        self._set_recv_status("escutando...", "green")
        threading.Thread(target=self._recv_worker,
                         args=(spk_name, mode, self._recv_stop),
                         daemon=True).start()

    def _stop_recv(self):
        if self._recv_stop:
            self._recv_stop.set()
            self._recv_stop = None
        self._recv_btn.config(text="Iniciar")
        self._set_recv_status("parado", "gray")

    def _recv_worker(self, spk_name, mode, stop_evt):
        try:
            modem.configure(mode)
            SR             = modem.SAMPLE_RATE
            DETECT_BLOCK   = SR // 100
            BLOCK          = modem.SYMBOL_LEN
            SYNC_THRESH    = 5e-3
            SILENCE_RMS    = 5e-3
            SILENCE_BLOCKS = 8
            SYNC_CONFIRM   = 2
            MAX_FRAME_SEC  = 600
            sil_needed     = SILENCE_BLOCKS * max(1, BLOCK // DETECT_BLOCK)

            spk      = sc.get_microphone(id=spk_name, include_loopback=True)
            audio_q  = queue.Queue(maxsize=SR * 10 // DETECT_BLOCK)

            capturing     = False
            buf           = []
            silence_count = 0
            sync_run      = 0
            started_at    = 0.0

            def _rec(recorder):
                while not stop_evt.is_set():
                    try:
                        d = recorder.record(numframes=DETECT_BLOCK)
                        audio_q.put_nowait(
                            np.asarray(d).reshape(-1).astype(np.float32))
                    except Exception:
                        pass

            with spk.recorder(samplerate=SR, channels=1, blocksize=SR * 2) as rec:
                threading.Thread(target=_rec, args=(rec,), daemon=True).start()

                while not stop_evt.is_set():
                    try:
                        block = audio_q.get(timeout=0.5)
                    except queue.Empty:
                        continue

                    rms    = float(np.sqrt(np.mean(block ** 2)))
                    p_sync = modem._goertzel_power(
                        block.astype(np.float64), modem.SYNC_FREQ)

                    if not capturing:
                        if p_sync > SYNC_THRESH and rms > SILENCE_RMS:
                            sync_run += 1
                        else:
                            sync_run = 0
                        if sync_run >= SYNC_CONFIRM * max(1, BLOCK // DETECT_BLOCK):
                            capturing     = True
                            buf           = [block]
                            silence_count = 0
                            sync_run      = 0
                            started_at    = time.time()
                            self._recv_q.put(("status_ui", ("frame detectado! capturando...", "orange")))
                    else:
                        buf.append(block)
                        silence_count = silence_count + 1 if rms < SILENCE_RMS else 0
                        elapsed       = time.time() - started_at
                        kb            = sum(b.nbytes for b in buf) / 1024
                        self._recv_q.put(("status_ui",
                            (f"capturando...  {elapsed:.0f}s  {kb:.1f} KB", "orange")))
                        too_long = elapsed > MAX_FRAME_SEC

                        if silence_count >= sil_needed or too_long:
                            signal    = np.concatenate(buf).astype(np.float32)
                            capturing = False
                            buf       = []
                            secs      = len(signal) / SR
                            try:
                                out = modem.decode(signal)
                                self._frame_idx += 1
                                ext  = _detect_ext(out)
                                path = os.path.join(OUT_DIR,
                                                    f"frame_{self._frame_idx:03d}{ext}")
                                with open(path, "wb") as f:
                                    f.write(out)
                                self._recv_q.put(("file", (path, len(out), secs)))
                            except Exception as e:
                                self._recv_q.put(("fail", (str(e), secs)))
                            self._recv_q.put(("status_ui", ("escutando...", "green")))
        except Exception as e:
            self._recv_q.put(("error", str(e)))

    # ------------------------------------------------------------------ poll

    def _poll(self):
        while not self._send_q.empty():
            msg, val = self._send_q.get_nowait()
            if msg == "progress":
                self._send_bar["value"] = val * 100
            elif msg == "status":
                self._send_status.set(val)
            elif msg == "done":
                self._send_bar["value"] = 100
                self._send_status.set("envio concluido!")
                self._send_btn.config(state="normal")
            elif msg == "error":
                self._send_status.set(f"ERRO: {val}")
                self._send_btn.config(state="normal")

        while not self._recv_q.empty():
            msg, val = self._recv_q.get_nowait()
            if msg == "status_ui":
                text, color = val
                self._set_recv_status(text, color)
            elif msg == "file":
                path, size, secs = val
                self._log(f"OK  {os.path.basename(path)}"
                          f"  ({size} B em {secs:.0f}s)\n"
                          f"    {path}\n\n")
            elif msg == "fail":
                err, secs = val
                self._log(f"ERRO  ({secs:.0f}s): {err}\n\n")
            elif msg == "error":
                self._set_recv_status(f"ERRO: {val}", "red")
                self._recv_btn.config(text="Iniciar")
                self._recv_stop = None

        self.root.after(200, self._poll)

    # ------------------------------------------------------------------ helpers

    def _set_recv_status(self, text, color):
        self._recv_status.set(text)
        self._recv_status_lbl.config(foreground=color)

    def _log(self, text):
        self._recv_log.config(state="normal")
        self._recv_log.insert("end", text)
        self._recv_log.see("end")
        self._recv_log.config(state="disabled")

    def _open_recv_dir(self):
        os.makedirs(OUT_DIR, exist_ok=True)
        os.startfile(OUT_DIR)


def main():
    root = tk.Tk()
    SonidataApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
