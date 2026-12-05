# MixMate

MixMate is a desktop app for planning DJ sets. It analyses your music for tempo, key and energy. It then builds sets that move smoothly in key and tempo, explains why it chose each song, and plans the transition between any two songs.

It runs on **Windows**, **macOS** and **Linux**.

## Features

- Import single audio files or whole folders (MP3, WAV, FLAC, OGG, M4A, AAC)
- Automatic analysis of BPM, musical key (shown in Camelot notation), energy and danceability with librosa
- Song-structure detection (intro, build-up, drop, outro) to find good mixing windows
- Set generation with Greedy Search or Beam Search, shaped by an energy curve you can draw
- A "Why?" view for every song in a set, with alternative songs ranked
- A transition analyzer with a Camelot-wheel view and suggested mixing techniques
- A dashboard of BPM, key and energy charts for your library
- Export sets as M3U playlists for DJ software and media players
- Song preview playback
- Several colour themes

Five original sample songs load on first launch so you can try everything right away. They are removed as soon as you import your own music, and come back if you clear your library.

## Installing

You need **Python 3.10 or newer**.

- **Windows:** install Python from [python.org](https://www.python.org/downloads/). During setup, tick **"Add python.exe to PATH"**. Leave **"tcl/tk and IDLE"** ticked, which is the default.
- **macOS:** install Python from [python.org](https://www.python.org/downloads/). The python.org installer includes a working Tk. With Homebrew, also run `brew install python-tk`.
- **Linux:** install Python and Tk with your package manager, for example `sudo apt install python3 python3-venv python3-tk`.

Then download this project. Either clone it with git or use **Code → Download ZIP** on GitHub and unzip it. Open a terminal in the project folder (on Windows, use PowerShell or Command Prompt) and run:

**Windows**

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Running

With the virtual environment activated:

```bash
python main.py
```

On Windows you can start it without a console window by running `.venv\Scripts\pythonw.exe main.py`.

The first song you analyse takes a little longer (about 10–20 seconds) while librosa warms up. After that each song takes about a second.

### Optional: M4A / AAC files

MP3, WAV, FLAC and OGG work out of the box. To analyse M4A or AAC files, [FFmpeg](https://ffmpeg.org/download.html) must be installed and on your PATH:

- Windows: `winget install ffmpeg`
- macOS: `brew install ffmpeg`
- Linux: `sudo apt install ffmpeg`

Without FFmpeg those songs still import with their tags, but they show as not analysed.

Song preview supports MP3, WAV and OGG.

## Where your library is stored

Imported songs are not copied. MixMate stores their file locations and analysis results in a small database:

| OS | Location |
| --- | --- |
| Windows | `%APPDATA%\MixMate\mixmate.db` |
| macOS | `~/Library/Application Support/MixMate/mixmate.db` |
| Linux | `~/.local/share/mixmate/mixmate.db` |

**Settings → Clear Library** empties it.

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests run on Windows, macOS and Linux through GitHub Actions on every push (see `.github/workflows/tests.yml`).

Project layout:

- `mixmate/models`: the data (what a song is)
- `mixmate/storage`: the SQLite library
- `mixmate/analysis`: audio analysis (tempo, key, energy, structure)
- `mixmate/algorithms`: set generation, scoring, transitions and explanations, independent of the UI
- `mixmate/ui`: the CustomTkinter interface
- `mixmate/system.py`: per-OS settings (data folder, font)
- `samples/`: the bundled sample songs and the script that generated them

## License

MIT. See [LICENSE](LICENSE).
