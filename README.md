# 🌸 Elsa-Cute-PurpleShot v1.1 ✨

A cute, dark-purple, Fedora-native screenshot and annotation utility inspired by Greenshot—built with **Python 3, GTK4, Libadwaita, and Cairo** for GNOME on Wayland.

## ✨ Features
- **Multi-Monitor 1:1 Region Capture** with purple crosshairs and a smooth 5x pixel zoom scope.
- **Post-Capture Destination Picker** (Open in Image Editor, Copy to Clipboard via `wl-copy`, Save Directly, Save As).
- **Vector & Layer Annotation Editor** with custom Photoshop/GIMP-style SVG tool icons:
  - **Auto-Fit & Zoom Controls:** Opens fitted to the window with `+`, `−`, `Fit`, `1:1`, and `Ctrl + Scroll` zoom.
  - **Smooth Canvas Panning:** Hand tool (`H`), `Spacebar + Drag`, or `Middle-Click + Drag`.
  - **Full Object Control:** Select (`V`) any shape, arrow, line, text, or pasted image to move or resize via corner/endpoint handles—hold **Shift** to lock aspect ratio or snap to squares, circles, and 45° angles.
  - **Paste Image Layers (`Ctrl+V`):** Drop clipboard images onto the canvas and resize/position them like any object.
  - **Rich Text Editing:** Double-click any text object in Select mode to edit text, font size, and **Bold / Italic / Underline / Strikethrough**.
  - **Smart Drop Shadow & Effects:** Per-object drop shadows when an object is selected, full-image drop shadow when nothing is selected, plus Pixelate/Obfuscate, Crop, and Torn-Edge borders.
- **Editor Shortcuts:** `Ctrl+Z` (Undo), `Ctrl+Y` (Redo), `Ctrl+C` (Copy), `Ctrl+V` (Paste Image), `Ctrl+S` (Save), `Delete` (Remove selected), `V` (Select), `H` (Hand/Pan), `Ctrl+0` (Fit), `Ctrl+1` (100%).
- **Built-in Settings & Self-Check** to verify system dependencies and customize your save folder, filename prefix (`Elsa-Cute_`), and default pen color.

## 📸 Screenshots

### Region Capture & 5x Zoom Scope
![Region Capture](screenshots/Capture.png)

### Main View & Destination Picker
![Main View](screenshots/Tool.png)

### General Settings
![General Settings](screenshots/General.png)

### System Self-Check
![System Self-Check](screenshots/Self-Check.png)

## 🚀 Installation (Fedora Workstation)

    git clone https://github.com/elsaballerina/Elsa-Cute-PurpleShot.git
    cd Elsa-Cute-PurpleShot
    ./install.sh

## 💡 Usage
- **Capture Region:** `python3 /path/to/Elsa-Cute-PurpleShot --capture`
  *(Tip: Bind this command to `Shift+Super+S` or `Print` in GNOME Settings → Keyboard → Custom Shortcuts.)*
- **Open Settings & Self-Check:** `python3 /path/to/Elsa-Cute-PurpleShot --settings` (or click **🌸 Elsa-Cute-PurpleShot ✨** in your GNOME app grid).

## 🧹 Uninstall

    ./uninstall.sh

## 📄 License
This project is licensed under the [MIT License](LICENSE).
