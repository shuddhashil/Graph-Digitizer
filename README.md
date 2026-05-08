# Graph-Digitizer

A lightweight Python desktop app to extract (X, Y) data points from graph images.
A free, open-source alternative to **GetData Graph Digitizer**.

## Features
- Open any graph image (PNG, JPG, etc.)
- Calibrate X and Y axes independently — linear or log₁₀ scale
- Pick multiple datasets ("Curve 1", "Curve 2", …) each with its own color
- Zoom (mouse wheel) and pan (right-click drag), with quality rendering on settle
- Multi-level undo / redo (`Ctrl+Z` / `Ctrl+Y`)
- Export to **CSV** or **JSON** (one dataset or all at once)
- Real-time cursor coordinates in the status bar

## Requirements
```bash
pip install pillow
```
Python 3.8+ with Tkinter (included in most standard Python installs).

## Usage
```bash
python graph_digitizer.py
```
1. Open an image (`Ctrl+O`)
2. Set axis limits (`L`) — click X min → X max → Y min → Y max and type the values
3. Switch to Pick mode (`P`) and click on your data points
4. Export with `Ctrl+S` (active dataset) or `Ctrl+Shift+S` (all datasets)

## Keyboard Shortcuts
| Key | Action |
|---|---|
| `O` / `Ctrl+O` | Open image |
| `L` | Set axis calibration |
| `P` / `Space` | Pick points mode |
| `Ctrl+S` | Export active dataset (CSV) |
| `Ctrl+Shift+S` | Export all datasets (CSV) |
| `Ctrl+Shift+J` | Export all datasets (JSON) |
| `Ctrl+L` | Add new dataset |
| `Ctrl+W` | Delete active dataset |
| `Tab` | Cycle to next dataset |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo |
| `+` / `-` / `0` | Zoom in / out / reset |
| `F1` | Show help |

## License
MIT License — see [LICENSE](LICENSE)
