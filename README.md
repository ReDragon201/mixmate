<img src="mixmate/assets/icon.png" alt="MixMate icon" width="128">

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

## Download

Get the latest version from the [**Releases page**](https://github.com/ReDragon201/mixmate/releases/latest). You don't need Python.

- **Mac:** download `macOS-arm64.dmg` for Apple silicon (M1 or newer) or `macOS-x86_64.dmg` for an Intel Mac (Apple menu → **About This Mac** shows which you have). Open it, and drag **MixMate** onto **Applications**. MixMate isn't signed with a paid Apple developer account, so the first time macOS says it can't check the app. Click **Done**, open **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. You only need to do this once.
- **Windows 10 / 11:** download the `.zip`, unzip it, and run **MixMate.exe** inside the **MixMate** folder. If Windows shows "Windows protected your PC", click **More info → Run anyway**. Keep MixMate.exe inside its folder.

On Linux, run MixMate from source (below).

## Running from source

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

Song preview supports MP3, WAV and OGG. These notes apply to the downloadable app too.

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

### Building the downloadable app

```bash
pip install -r requirements.txt pyinstaller
python packaging/build.py
```

This builds the app for the computer you run it on: a `.dmg` on a Mac, a `.zip` on Windows. The result goes in `dist/release/`. The built app runs its own self-test (it analyses a sample song) before it is packaged, so a broken build stops there.

To publish a release for both systems, set `__version__` in `mixmate/__init__.py`, commit, and push a matching tag:

```bash
git tag v1.0.0
git push origin v1.0.0
```

GitHub Actions (`.github/workflows/release.yml`) then builds the Mac and Windows apps and publishes them on the Releases page. You can also run that workflow by hand from the **Actions** tab. That builds both without publishing, and you can download the results from the run.

Project layout:

- `mixmate/models`: the data (what a song is)
- `mixmate/storage`: the SQLite library
- `mixmate/analysis`: audio analysis (tempo, key, energy, structure)
- `mixmate/algorithms`: set generation, scoring, transitions and explanations, independent of the UI
- `mixmate/ui`: the CustomTkinter interface
- `mixmate/system.py`: per-OS settings (data folder, font)
- `mixmate/assets/`: the app icon and the script that draws it (`python mixmate/assets/generate_icon.py`)
- `samples/`: the bundled sample songs and the script that generated them
- `packaging/`: the build recipe for the downloadable app

## License

MIT. See [LICENSE](LICENSE).
