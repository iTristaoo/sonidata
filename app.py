"""
Sonidata — dashboard Gradio.
Aba CODIFICAR: sobe arquivo -> gera WAV pra tocar no Discord.
Aba DECODIFICAR: sobe WAV gravado -> recupera arquivo original.
"""
import os
import tempfile
import gradio as gr
import modem

OUT_DIR = os.path.join(tempfile.gettempdir(), "sonidata")
os.makedirs(OUT_DIR, exist_ok=True)


def do_encode(file_path):
    if not file_path:
        return None, None, "Sobe um arquivo primeiro."
    with open(file_path, "rb") as f:
        data = f.read()
    sig = modem.encode(data)
    base = os.path.splitext(os.path.basename(file_path))[0]
    wav_path = os.path.join(OUT_DIR, base + "_sonidata.wav")
    modem.save_wav(wav_path, sig)
    secs = len(sig) / modem.SAMPLE_RATE
    info = (
        f"Arquivo: {os.path.basename(file_path)} ({len(data)} bytes)\n"
        f"Audio gerado: {secs:.1f} s @ {modem.SAMPLE_RATE} Hz\n"
        f"16-FSK ({modem.DATA_FREQS[0]}-{modem.DATA_FREQS[-1]} Hz) + RS(255,223)\n"
        f"WAV salvo. Toque ele na chamada do Discord."
    )
    return wav_path, wav_path, info


def do_decode(wav_path, orig_name):
    if not wav_path:
        return None, "Sobe o WAV gravado primeiro."
    sig = modem.load_wav(wav_path)
    try:
        data = modem.decode(sig)
    except Exception as e:
        return None, f"FALHOU: {e}"
    name = orig_name.strip() if orig_name and orig_name.strip() else "recuperado.bin"
    out_path = os.path.join(OUT_DIR, name)
    with open(out_path, "wb") as f:
        f.write(data)
    return out_path, f"Recuperado: {len(data)} bytes -> {name}"


with gr.Blocks(title="Sonidata") as demo:
    gr.Markdown("# Sonidata\nArquivo <-> som (16-FSK + Reed-Solomon). Transmite dados por audio.")

    with gr.Tab("Codificar (arquivo -> som)"):
        in_file = gr.File(label="Arquivo de entrada", type="filepath")
        btn_enc = gr.Button("Gerar audio", variant="primary")
        out_audio = gr.Audio(label="Previa do audio", type="filepath")
        out_wav = gr.File(label="Baixar WAV")
        enc_info = gr.Textbox(label="Info", lines=4)
        btn_enc.click(do_encode, inputs=in_file, outputs=[out_audio, out_wav, enc_info])

    with gr.Tab("Decodificar (som -> arquivo)"):
        in_wav = gr.Audio(label="WAV gravado", type="filepath")
        name_box = gr.Textbox(label="Nome do arquivo de saida", value="recuperado.bin")
        btn_dec = gr.Button("Recuperar arquivo", variant="primary")
        out_file = gr.File(label="Arquivo recuperado")
        dec_info = gr.Textbox(label="Info", lines=2)
        btn_dec.click(do_decode, inputs=[in_wav, name_box], outputs=[out_file, dec_info])

if __name__ == "__main__":
    demo.launch(inbrowser=True)
