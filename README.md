# Dark Cloud Mod Manager

Tools for modding the Chronicle PC port of Dark Cloud: the **Mod Manager** (turn mods on/off,
build and play), the **Creation Kit** (items, shops, enemies, text), the **World Editor** (dungeon
floors, towns) and the shader pack installer.

## Download

**[Download the Mod Manager (zip)](https://github.com/rebell0w/dark-cloud-mod-manager/releases/latest/download/Dark-Cloud-Mod-Manager.zip)**

## Install

1. Unzip the download into a folder (for example `DarkCloudPC`). You get a `ModManager` folder and the
   launchers: `Dark Cloud Mod Manager.bat`, `Dark Cloud Creation Kit.bat`,
   `Dark Cloud World Editor.bat`, `Dark Cloud Shader Pack.bat` (in this repo: `launchers/`).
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
