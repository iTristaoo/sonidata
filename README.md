# Sonidata

Transmite arquivos binários arbitrários por **audio**, sobrevivendo à compressão Opus do Discord.

Um arquivo entra, vira um chiado de ~1 minuto, passa por uma call de voz, e sai do outro lado **bit a bit idêntico ao original**.

---

## Como funciona — tintim por tintim

### Visão geral do pipeline

```
EMISSOR
arquivo → [header + CRC32] → [Reed-Solomon] → [4-band FSK] → áudio PCM → alto-falante

RECEPTOR
microfone/loopback → [detecção de sync] → [FFT por banda] → [Reed-Solomon] → arquivo
```

---

### 1. Header e proteção de integridade

Antes de qualquer codificação, o payload recebe um header de **8 bytes**:

```
[ 4 bytes: tamanho original (big-endian uint32) ]
[ 4 bytes: CRC32 do conteúdo original            ]
[ N bytes: dados                                  ]
```

O CRC32 garante que, mesmo que o Reed-Solomon corrija todos os erros sem reclamar, qualquer corrupção silenciosa restante ainda seja detectada na entrega.

---

### 2. Reed-Solomon — o escudo contra erros

O payload é dividido em blocos de **223 bytes** (modo normal) ou **207 bytes** (modo Discord).  
Cada bloco passa pelo codec **RS(255, k)**:

| Modo | Dados/bloco | Paridade | Bloco saída | Erros corrigíveis |
|------|------------|----------|-------------|-------------------|
| normal  | 223 B | 32 B | 255 B | até 16 bytes/bloco |
| discord | 207 B | 48 B | 255 B | até 24 bytes/bloco |

**Por que funciona:**  
Reed-Solomon trata cada byte como um elemento de um **Corpo de Galois GF(2⁸)** — aritmética modular onde os resultados nunca saem do intervalo 0–255. Cada byte é representado como um polinômio de grau 7 sobre GF(2), e as operações (soma = XOR, multiplicação = shifts + redução pelo polinômio primitivo `x⁸ + x⁴ + x³ + x² + 1 = 0x11D`) garantem que todos os cálculos permaneçam dentro de 1 byte.

Os 32/48 bytes de paridade são gerados por divisão polinomial. Na decodificação, três algoritmos cooperam para corrigir erros:
1. **Berlekamp-Massey** — monta o polinômio localizador de erros
2. **Busca de Chien** — acha as posições exatas dos bytes corrompidos
3. **Algoritmo de Forney** — calcula o valor original de cada byte corrompido

---

### 3. Modulação — 4-band 8-FSK

Após o RS, os bytes codificados são convertidos em áudio por **FSK multi-banda**.

#### Layout de frequências

O espectro de voz (~600–5500 Hz) é dividido em **4 bandas independentes**:

```
Banda A: 600, 750, 900, 1050, 1200, 1350, 1500, 1650 Hz  (8 tons)
Banda B: 1800, 1950, 2100, 2250, 2400, 2550, 2700, 2850 Hz
Banda C: 3000, 3150, 3300, 3450, 3600, 3750, 3900, 4050 Hz
Banda D: 4200, 4350, 4500, 4650, 4800, 4950, 5100, 5250 Hz
Sync:    5500 Hz  (fora das bandas de dados)
```

Espaçamento de **150 Hz** entre tons dentro de cada banda.  
Gap de **150 Hz** entre bandas.  
Amplitute de **0.25 por banda** → pico máximo 1.0 quando todas as 4 bandas tocam juntas.

#### Por que 4 bandas simultâneas?

Com uma única banda FSK (ex: 16-FSK), cada símbolo carrega `log₂(16) = 4 bits`.  
Com 4 bandas independentes, cada período de símbolo toca **4 tons ao mesmo tempo** — um em cada banda — carregando `4 × 3 = 12 bits` por símbolo.

Isso multiplica o throughput por **3×** sem aumentar a complexidade do Goertzel (cada banda é analisada independentemente pela FFT).

#### Codificação bit a bit

Os bytes RS-codificados são convertidos em **bitstream** e agrupados em chunks de **12 bits** (= 1 símbolo):

```
12 bits → [ 3 bits banda A | 3 bits banda B | 3 bits banda C | 3 bits banda D ]
           → índice 0-7 em cada banda → frequência específica de cada banda
```

Cada símbolo = 4 tons simultâneos = 1 amostra PCM composta por 4 senóides somadas.

#### Duração do símbolo

| Modo | SYMBOL_MS | SYMBOL_LEN | Resolução FFT | Espaçamento/Resolução |
|------|-----------|-----------|---------------|----------------------|
| normal  | 10 ms | 480 amostras | 100 Hz | 1.5× ✓ |
| discord | 20 ms | 960 amostras | 50 Hz  | 3.0× ✓ |

O modo Discord usa 20 ms para **alinhar com os frames Opus do Discord** (que também são 20 ms), evitando descontinuidades de fase nas bordas de frame que corrompem símbolos menores.

---

### 4. Preâmbulo de sincronização

Antes dos dados, o emissor toca **12 símbolos do tom de sync** (5500 Hz puro).  
O receptor monitora continuamente a energia em 5500 Hz vs. a energia nas bandas de dados:

```python
if p_sync > p_dados * 2 and p_sync > 5e-3:
    sync_run += 1
if sync_run >= 2 * (SYMBOL_LEN // DETECT_BLOCK):
    # preâmbulo confirmado → início dos dados
```

Só dispara captura após **2 blocos consecutivos** de sync confirmado — evita falso positivo com ruído ambiental.

---

### 5. Detecção FFT (substituiu Goertzel)

A detecção original usava o **algoritmo de Goertzel** — um filtro IIR que calcula a potência em uma frequência específica. Era correto mas **lento**: loop Python puro sobre 480 amostras, repetido 32+ vezes por símbolo.

Substituído por **FFT numpy**:

```python
def _detect_symbol(samples):
    mag_sq = np.abs(np.fft.rfft(samples)) ** 2   # UMA FFT
    return tuple(int(np.argmax(mag_sq[bins])) for bins in _BAND_BINS)
```

Uma FFT por símbolo, todos os 32 bins consultados em vetor — **10–50× mais rápido**, eliminando os `data discontinuity` no loopback do Windows.

Os bin indices são pré-calculados no load do módulo:
```python
_BAND_BINS = [[round(f * SYMBOL_LEN / SAMPLE_RATE) for f in band] for band in BANDS]
```

---

### 6. Receptor com thread dedicada

O receptor usa **2 threads**:

```
Thread 1 (recording):  grava → fila → grava → fila → ...  (nunca processa)
Thread 2 (processing): fila → FFT → detecta sync → acumula → decodifica
```

Thread 1 nunca para de gravar. Mesmo que Thread 2 demore 50 ms processando, os blocos de áudio já estão na fila. Elimina o `data discontinuity` causado pelo GIL do Python.

Buffer da fila: ~10 segundos de áudio (`SR * 10 // DETECT_BLOCK` blocos).

---

### 7. Fim de frame — detecção de silêncio

O emissor adiciona **300 ms de silêncio** ao final do sinal.  
O receptor detecta fim de frame quando `RMS < 5e-3` por **8 blocos consecutivos** (~80 ms).

O threshold de silêncio na decodificação usa RMS em vez de amplitude pico:
```python
if np.sqrt(np.mean(seg ** 2)) < 0.15:
    break
```
`0.15` fica entre o nível de ruído (~0.08) e o menor sinal válido (1 banda ativa ≈ 0.177 RMS).

---

## Velocidade

| Configuração | Bits/símbolo | Taxa bruta | Taxa efetiva | 163 KB |
|---|---|---|---|---|
| original (16-FSK 40ms) | 4 | 100 bit/s | ~10 B/s | ~4.5h |
| dual 16-FSK 10ms | 8 | 800 bit/s | ~82 B/s | ~33 min |
| **4-band 8-FSK 10ms (padrão)** | **12** | **1200 bit/s** | **~130 B/s** | **~21 min** |
| 4-band 8-FSK 20ms (discord) | 12 | 600 bit/s | ~60 B/s | ~45 min |

Limite físico do FSK em banda de voz (~600–5500 Hz): **~500 B/s** com RS overhead.

---

## Instalação

```bash
pip install numpy reedsolo sounddevice soundcard Pillow gradio
```

---

## Uso

### GUI (recomendado)
```bash
python gui.py
```

### Linha de comando

**Emissor:**
```bash
python sender.py arquivo.jpg              # loopback normal
python sender.py arquivo.jpg --discord    # modo Discord (Opus-safe)
python sender.py arquivo.jpg --save out.wav  # salva WAV também
python sender.py --list                   # lista dispositivos
```

**Receptor:**
```bash
python receiver.py                        # loopback alto-falante padrão
python receiver.py --speaker "GK65"      # loopback de alto-falante específico
python receiver.py --discord             # modo Discord
python receiver.py --list                # lista dispositivos
```

**Decode de WAV:**
```bash
python decoder.py out.wav --out arquivo_recuperado.jpg
```

**Testes:**
```bash
python test_loopback.py
```

---

## Modos

| Flag | SYMBOL_MS | RS paridade | Uso |
|------|-----------|-------------|-----|
| (padrão) | 10 ms | 32 bytes | loopback local, testes |
| `--discord` | 20 ms | 48 bytes | Discord / Opus real |

> Emissor e receptor **devem usar o mesmo modo**.

---

## Estrutura do projeto

```
sonidata/
├── modem.py        # core: encode/decode, FSK, RS, FFT, configure()
├── sender.py       # CLI emissor com barra de progresso
├── receiver.py     # CLI receptor com thread de recording
├── decoder.py      # CLI decode de WAV → arquivo
├── gui.py          # interface gráfica Tkinter
├── app.py          # interface web Gradio (WAV only)
└── test_loopback.py # suite de testes roundtrip + ruído
```

---

## Limitações conhecidas

- **Drift de timing**: transmissões longas (>500 KB) podem sofrer drift de alinhamento de símbolo sem mecanismo de correção.
- **Discord não testado**: o pipeline foi validado em loopback local; comportamento real sob Opus depende das configurações de codec do servidor.
- **Sem retransmissão**: falha em 1 bloco RS = arquivo perdido; não há protocolo ACK/NAK.
- **Single-carrier**: não usa OFDM; throughput máximo ~500 B/s dentro da banda de voz.
