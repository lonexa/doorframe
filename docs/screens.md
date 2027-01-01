# Putting it on a screen

Doorframe is a web page, so anything with a current browser can show it. The server and the screen can be the same device or two different ones.

## A tablet or a TV with a browser

Run Doorframe on whatever runs Frigate, with `listen = "0.0.0.0"` and a `DOORFRAME_TOKEN`. On the tablet, open this once:

```
http://<server>:8099/?token=<your token>
```

The token moves into a cookie and leaves the address bar. Then use the browser's "Add to home screen", or a kiosk browser app, and turn off the screen's sleep timer.

Browsers don't play sound on a page nobody has touched. If a chime was blocked, the screen says **Tap for sound**; one tap is enough until the page is next loaded. Kiosk browsers usually have a setting for this.

## A Raspberry Pi or a mini PC with a monitor

[contrib/doorframe.service](../contrib/doorframe.service) runs the server, and [contrib/kiosk.service](../contrib/kiosk.service) opens one full-screen Chromium without a desktop. They're written for Debian 12 or newer and a user called `frame`:

```bash
sudo apt install cage chromium pipx
sudo useradd -m -G video,render,input frame
sudo -iu frame pipx install git+https://github.com/lonexa/doorframe
# put doorframe.toml in /home/frame, then:
sudo cp contrib/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now doorframe kiosk
```

These two unit files are a starting point. They haven't been tried on every board, and graphics drivers differ: if the browser doesn't open, `journalctl -u kiosk` says why.

If live video stutters on a slow board, set `live = false` under `[frigate]`. The takeover then shows still pictures, up to four a second. Lower-resolution streams help too: Doorframe uses the first stream listed under the camera's `live: streams:` in Frigate's config.

## Several screens

They all follow the same server. Add `?pages=` to give one its own set: `http://<server>:8099/?pages=weather,cameras`. A tap that clears an alert clears it on every screen.
