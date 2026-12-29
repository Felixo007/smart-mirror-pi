# Smart Mirror Pi

A local mirror dashboard for a portrait or landscape display. The screen shows a clock, daily tasks and appointments. An optional OpenCV component can switch profiles when a consenting user is recognized.

## Run without a camera

Install Python 3.10–3.13. No third-party packages are needed for the demo.

```sh
python server.py --check
python server.py --demo
```

Open [127.0.0.1:8765](http://127.0.0.1:8765) in a browser. Demo mode uses synthetic data and keeps the camera and weather requests off. Stop the process with Ctrl+C.

## Configure a mirror

Copy `config.example.json` to `config.json` and set your display preferences. Start `python server.py` for the normal local view. The camera is off by default. Keep the display out of sight of visitors if you add sensitive events. Face recognition is for personalization only.

For the optional camera setup, use Raspberry Pi OS 64-bit Desktop. Review `install_pi.sh` before running `bash install_pi.sh` as your desktop user. The installer uses apt and a virtual environment and downloads model weights with verification. Read [third-party notices](DRITTANBIETER.md) first. Run `.venv/bin/python recognition_cli.py --help` to list enrollment and removal commands. Only enroll people with their consent. Keep `data/`, `models/` and your personal configuration private.

## Tests

Run `python -m unittest discover -s tests -v`. Tests use synthetic inputs for profile handling, camera failures and the HTTP server. The directory symlink test skips on systems without symlink privileges. Check your actual camera, lighting and display on the target device.
