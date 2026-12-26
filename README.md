# Dark Cloud Mod Manager

**[Join the Discord](https://discord.gg/QbbnSPR5p)** for help, news and people to play with.

Tools for modding the Chronicle PC port of Dark Cloud: the **Mod Manager** (turn mods on/off,
build and play), the **Creation Kit** (items, shops, enemies, text), the **World Editor** (dungeon
floors, towns) and the shader pack installer.

## Download

**[Download the Mod Manager (zip)](https://github.com/rebell0w/dark-cloud-mod-manager/releases/latest/download/Dark-Cloud-Mod-Manager.zip)**

## Install

1. Unzip the download into a folder (for example `DarkCloudPC`). You get a `ModManager` folder and the
   launchers: `Dark Cloud Mod Manager.bat`, `Dark Cloud Creation Kit.bat`,
   `Dark Cloud World Editor.bat`, `Dark Cloud Avatar Creator.bat` (every character as mix-and-match parts; sends avatars to the Avatars mod as townspeople or outfits for Toan; needs the Model Swap mod, not Blender), `Dark Cloud Shader Pack.bat` (in this repo: `launchers/`).
2. No Chronicle yet? Put `launchers/Setup_Chronicle.bat` in that folder too and drag your own
   Dark Cloud (USA) `.iso` onto it. It installs the build tools, downloads Chronicle into
   `DarkCloudPC\Chronicle` at the pinned commit with the base patch, builds it and extracts the game data.
3. Double-click **Dark Cloud Mod Manager.bat**.

## Base source

The mods are made against Chronicle at a pinned commit plus a base patch, not plain upstream master:
`base/base.json` names the Chronicle and Kazarov (submodule) commits, and `base/chronicle-base.patch`
(`git apply` it from the Chronicle folder) adds the code the mods build on (hot reload, room editor,
skin replacement, glTF models, soundtrack). Setup_Chronicle.bat does both.

Then get mods from [dark-cloud-mods](https://github.com/rebell0w/dark-cloud-mods).

Older versions: [all releases](https://github.com/rebell0w/dark-cloud-mod-manager/releases).

## Any set of mods

- Turning a mod on brings what it needs; turning one off says what goes with it and what stays in your saves.
- **Profiles** (top of the Mods tab): Vanilla, Vanilla+, Remastered, Expanded, Open World, Multiplayer, Complete, and
  your own (**Save as...**).
- Every build starts from the original source and data and holds exactly the mods that are on. A build that failed, or
  one made with other mods, is never started.
- Before saves are first played with other mods they are copied to `Chronicle\port\run\save_backups` (the last ten).
- **Check All Mods On** says what is missing, of the wrong version, incompatible or shared. A failed build names the mods
  whose lines the compiler complained about.

`services/` holds the small engine additions several mods share (see the modding guide, section 3).

## Modded co-op

**Co-op Build & Play** (Mods tab) builds [Dark Cloud Co-op](https://github.com/Jepjr/Dark-Cloud-Co-op)
with your enabled mods and starts it (or from the command line: `py dccoop.py`, `py dccoop.py list`).
The first time it downloads the co-op source and a git copy of Chronicle into `CoopBuild` beside your
`DarkCloudPC` folder. It installs into `Chronicle\mods\Dark Cloud Co-op Graphics` and writes
`Modded Co-op.zip` for friends who don't use the Mod Manager.

Co-op games run frame by frame in step and only link when both players have the exact same build, so:

- Everyone turns on the same mods (same versions), or one player sends the zip. The order of the list does not matter,
  and mods that are only pictures or sounds (`"multiplayer": "client"`, such as HD Textures) may differ.
  When they don't match, the joining player's title says which mods and versions are missing; MULTIPLAYER > MODS lists them.
  It also offers to download the host's version, which works when that exact build is a release (tag `v<version>`, the
  zip attached, its `content-version` in the notes) of the repository named in `launcher\update.ps1`.
- A code mod only goes in when it is made for co-op: a `coop/` folder (patches made against the co-op
  source, `coop/source/`, `coop/with/OTHER/`) or `"coop": true` in mod.json (its own patches fit as they
  are and change nothing that would differ between the players' games). The rest are left out and listed.
- Content mods (`data/`) need nothing: the co-op game plays the Mod Manager's `data_modded`.
