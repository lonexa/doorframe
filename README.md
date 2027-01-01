# Doorframe

**A photo frame that turns into your door camera when someone's there.**

![A landscape photo with a clock. A person comes up the path, and the whole screen becomes the front door camera with a glowing border. They leave, and the photo comes back.](docs/demo.gif)

Doorframe puts your photos, the weather and your cameras on a spare monitor, tablet or TV. When [Frigate](https://frigate.video) sees someone, the camera takes over the whole screen, with a chime if you want one. When they've gone, the photos come back.

It needs only Frigate itself. There's no Home Assistant, no MQTT broker and no cloud account to set up: Doorframe listens to the same live feed that Frigate's own web page uses.

## Try it in a minute

You need Python 3.11 or newer. No cameras are needed: the demo invents a house.

```bash
git clone https://github.com/lonexa/doorframe.git
cd doorframe
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/doorframe demo
```

Open http://127.0.0.1:8099. Someone comes to the door within about ten seconds. Later a cat crosses the garden and *doesn't* take the screen, because no rule asks for cats.

## Set it up

```bash
cp doorframe.example.toml doorframe.toml   # then edit it
.venv/bin/doorframe check                  # tries every part and says what works
.venv/bin/doorframe
```

A working config can be this short:

```toml
[frigate]
url = "http://192.0.2.10:5000"

[photos]
folder = "~/Pictures"
```

`check` tells you what it found:

```
ok    Frigate 0.18.4 at http://192.0.2.10:5000
ok    camera front_door: live video
ok    the feed of detections
ok    1204 photos in ~/Pictures
```

### With Docker

```bash
cp doorframe.example.toml doorframe.toml   # set folder = "/photos"
cp .env.example .env                       # set DOORFRAME_TOKEN, PHOTOS and TZ
docker compose up -d
```

Then open `http://<server>:8099/?token=<your token>` once on each screen.

For wall tablets, a Raspberry Pi that boots straight into it, and several screens with different pages, see [Putting it on a screen](docs/screens.md).

## Deciding what takes the screen

Rules are read from the top, and the first one that fits is used.

```toml
[[rules]]
labels = ["person"]
cameras = ["front_door"]
zones = ["porch"]        # Frigate's zones
hold = 20                # stay this many seconds after they've gone
chime = "always"         # even in quiet hours

[[rules]]
labels = ["car"]
when = "night"           # after sunset
chime = "never"
```

Some things it does so that you don't have to think about them:

- **A parked car gives the screen back.** If it drives off later, that counts as news again. A person standing still keeps the screen, because they're still at your door.
- **One visitor, one chime.** Frigate sometimes loses someone and finds them again. A second chime at the same camera waits a minute.
- **A tap clears it.** That visitor stays hidden, and the next one shows.
- **It gives up eventually.** Someone sitting on the porch for an hour gets five minutes of your screen (`max_seconds`).
- **It says when it can't see.** If Frigate stops answering, or a camera has no picture, the screen says so and doesn't leave an old picture up as if it were live.

## What's on it the rest of the time

| | |
|---|---|
| ![Weather: now, the next ten hours and four days](docs/weather.png) | ![All four cameras in a grid](docs/cameras.png) |

- **Photos** from a folder, each shown once before any repeats. Portrait photos get a blurred backdrop. They're shrunk on the server, so a slow board isn't asked to decode 12 megapixels, and nothing is written to disk.
- **Weather** from [Open-Meteo](https://open-meteo.com), anywhere in the world, without a key.
- **Cameras**, including ones Frigate doesn't have, if they offer a snapshot address.
- **Checks**: name the things that should be up, and a pill appears on the screen when one isn't.
- **Quiet hours**: a dim, slowly drifting clock, or a black screen. Visitors still show.

Every setting is in [doorframe.example.toml](doorframe.example.toml), with a comment. A misspelled one is an error that suggests the right name.

## Other things can use the screen too

A doorbell button, a script or a washing machine can put up a message, with or without a camera:

```bash
curl http://127.0.0.1:8099/api/alert \
  -H "Authorization: Bearer $DOORFRAME_TOKEN" \
  -d '{"title": "Doorbell", "camera": "front_door", "seconds": 30, "chime": "always"}'
```

`title` is the only field you need. `POST /api/dismiss` clears the screen.

## Who can see your cameras

- By default Doorframe answers only to the machine it runs on. To let other screens in, it insists on a token.
- Browsers talk only to Doorframe, which passes pictures and live video through. They never get Frigate's address or login.
- It makes no other connections: Frigate, your own cameras and checks, and Open-Meteo if you ask for weather (which receives the latitude and longitude you set).
- There's no HTTPS built in. On your home network, the token and the pictures travel unencrypted. For anything beyond that, put a reverse proxy or a VPN in front.

## How it works

It's a small Python server with one dependency (Pillow), and a page in plain JavaScript with no build step.

1. The server connects to Frigate's `/ws` and reads its `events` messages. After a lost connection it asks for the list of current events, so nobody who left in the meantime stays on screen.
2. [`alerts.py`](src/doorframe/alerts.py) decides what shows. It has no network code and takes the time as an argument, which is why its rules are easy to test and to change.
3. The page gets the whole state over server-sent events each time something changes. It reloads itself after an update, so a screen you never touch doesn't go stale.
4. On a takeover, a still picture shows right away. Live video (Frigate's go2rtc stream over MSE) replaces it once it plays, and the stills return if it stops.

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/playwright install chromium
.venv/bin/pytest
```

The tests and the demo run the real program against a [stand-in for Frigate](src/doorframe/demo.py) that speaks its protocol.

## Limits

- Tested with Frigate 0.18.4, on both its open port (5000) and its login port (8971). Older versions may work, but they haven't been tested.
- Live video needs a go2rtc stream for the camera, in H.264 or a codec your browser can play. Without one you get still pictures, up to four a second.
- There's no sound from the cameras and no two-way talk.
- No HEIC photos, and no Immich or Google Photos albums yet: it reads a folder.
- The page is in English. Dates and times follow the browser's language.
- It's a display, not an alarm. Don't rely on it for safety.

Doorframe is an independent project and isn't affiliated with Frigate. Weather data is by [Open-Meteo.com](https://open-meteo.com) (CC BY 4.0), whose free service is for non-commercial use.

## License

[MIT](LICENSE)
