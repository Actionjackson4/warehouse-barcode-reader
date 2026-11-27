# Warehouse Barcode / OCR Reader

Senior Design project: vision software for a warehouse inventory drone.

The drone will photograph **shelf location tags** and **pallet labels**. This program turns those photos into IDs so they can later be checked against a warehouse database.

This repo is the **scanning demo** only. It does not fly the drone or query a database yet.

---

## What it does

1. Finds real 1D/2D barcodes (Code 128, Code 39, QR, and similar).
2. If the bars are too small or blurry, reads the printed text with OCR.
3. Prints each ID, its type, and where it was found.
4. Optionally saves a marked-up image with boxes around every ID.

### Label styles tested

| Style | Example ID | How it is read |
| --- | --- | --- |
| Pallet sticker on wrapped inventory | `15-250220` | Code 128 barcode |
| Shelf stickers on a rack upright | `F2-B05-3R` | Printed text (OCR) when bars are too small |

Shelf code meaning: `F2` = floor, `B05` = bay, `3` = level, `R`/`L` = side of the upright.

The program is **not locked** to the sample photos. Similar warehouse pictures with different codes can be dropped in.

---

## What’s in this repo

```
barcode_reader.py          # main program
requirements.txt           # Python packages
program_overview.txt       # short one-page description
samples/
  pallet_example.jpg       # sample pallet photo
  shelf_example.jpg        # sample shelf / rack photo
  annotated/
    pallet_demo.jpg        # example output with boxes drawn
    shelf_demo.jpg         # example output with boxes drawn
README.md                  # this file
```

Do **not** copy a `.venv` folder from someone else’s machine. Create your own (steps below).

---

## Requirements

- macOS (tested) or Linux
- Python **3.12+**
- Homebrew (macOS): https://brew.sh
- System library: **zbar** (needed by `pyzbar`)

Windows is possible but zbar install is different; use a Mac/Linux machine if you can.

---

## Setup (Mac)

```bash
# 1. Install system dependency
brew install zbar

# 2. Clone this repo (or unzip it), then enter the folder
cd "/path/to/this/repo"

# 3. Create a virtual environment
python3.12 -m venv .venv
source .venv/bin/activate

# 4. Install Python packages
pip install --upgrade pip
pip install -r requirements.txt
```

If `python3.12` is missing:

```bash
brew install python@3.12
```

First OCR run may download model files and take a bit longer.

---

## How to run

Always activate the venv first:

```bash
source .venv/bin/activate
```

### Basic scan

```bash
python barcode_reader.py samples/pallet_example.jpg
python barcode_reader.py samples/shelf_example.jpg
```

Expected pallet result:

```text
15-250220  CODE128       zxing   ...
```

Expected shelf result (all six location codes):

```text
F2-B05-3R  OCR           ocr     ...
F2-B05-2R  OCR           ocr     ...
F2-B05-1R  OCR           ocr     ...
F2-B04-3L  OCR           ocr     ...
F2-B04-2L  OCR           ocr     ...
F2-B04-1L  OCR           ocr     ...
```

### JSON (good for a future database)

```bash
python barcode_reader.py samples/pallet_example.jpg --json
```

### Save a photo with boxes drawn

```bash
mkdir -p output
python barcode_reader.py samples/pallet_example.jpg --annotate output/pallet_marked.jpg
python barcode_reader.py samples/shelf_example.jpg --annotate output/shelf_marked.jpg
open output/pallet_marked.jpg
open output/shelf_marked.jpg
```

Compare your results to `samples/annotated/` if you want to see what success looks like.

### Your own photos

```bash
python barcode_reader.py /path/to/your_photo.jpg --annotate output/marked.jpg
```

A typical image takes a few seconds after the first run.

---

## Useful flags

| Flag | Meaning |
| --- | --- |
| `--json` | Machine-readable output |
| `--annotate PATH` | Save image with boxes |
| `--no-ocr` | Skip OCR text fallback |
| `--no-rotate` | Skip tilted-label retries (faster) |

---

## Demo script (about 2 minutes)

1. Open the sample photos in Preview.
2. Warm up once: `python barcode_reader.py samples/pallet_example.jpg`
3. Show pallet scan + annotated image.
4. Show shelf scan + all six location codes.
5. Optional: show `--json` and explain that format is what a database would receive.

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `No module named ...` | Run `source .venv/bin/activate`, then `pip install -r requirements.txt` |
| `pyzbar` / libzbar errors | `brew install zbar` |
| Wrong Python | Use `python3.12 -m venv .venv` |
| No barcodes found | Get closer / brighter photo; shelf bars need to be larger in the frame for real barcode decode |
| Slow first run | Normal — OCR models may download once |

---

## Notes for teammates

- Share this **git repo** or a zip **without** `.venv/` and without local `output/` debug files.
- Sample photos are included so the demo works immediately.
- Next project steps (not in this repo yet): live camera / drone capture, and matching shelf ID vs pallet ID in a database.
