// One camera on the screen. A still picture shows at once; live video replaces it when it starts, and the stills come
// back if it stops. Live video is go2rtc's MSE stream: fragmented MP4 over a WebSocket, fed to a <video>.

const CODECS = ["avc1.640029", "avc1.64002A", "avc1.640033", "hvc1.1.6.L153.B0"];

export class CameraView {
  constructor(camera, { live, named, every }) {
    this.camera = camera;
    this.every = every;
    this.live = live && camera.live && "MediaSource" in window;
    this.element = document.createElement("div");
    this.element.className = "view";
    this.element.dataset.camera = camera.name;
    this.image = document.createElement("img");
    this.image.alt = "";
    this.element.append(this.image);
    if (named) {
      const name = document.createElement("div");
      name.className = "name";
      name.textContent = camera.title;
      this.element.append(name);
    }
    this.failures = 0;
    this.still();
    if (this.live) this.play();
  }

  destroy() {
    this.destroyed = true;
    clearTimeout(this.stillTimer);
    clearTimeout(this.retryTimer);
    this.stopVideo();
    URL.revokeObjectURL(this.image.src);
    this.element.remove();
  }

  // ---------------------------------------------------------------- still pictures
  async still() {
    clearTimeout(this.stillTimer);
    if (this.destroyed || this.playing) return;
    const started = performance.now();
    try {
      const height = Math.min(1080, Math.ceil((this.element.clientHeight || 720) * devicePixelRatio / 180) * 180);
      const answer = await fetch(`/camera/${encodeURIComponent(this.camera.name)}?h=${height}`, { signal: AbortSignal.timeout(12000) });
      if (!answer.ok) throw new Error(answer.statusText);
      const url = URL.createObjectURL(await answer.blob());
      const old = this.image.src;
      this.image.src = url;
      await this.image.decode();
      if (old) URL.revokeObjectURL(old);
      this.failures = 0;
      this.element.classList.remove("lost");
    } catch {
      this.failures += 1;
      if (this.failures >= 3) this.element.classList.add("lost");   // better no picture than an old one that looks live
    }
    if (this.destroyed) return;
    const wait = this.failures ? 1500 : Math.max(0, this.every - (performance.now() - started));
    this.stillTimer = setTimeout(() => this.still(), wait);
  }

  // ---------------------------------------------------------------- live video
  play() {
    const codecs = CODECS.filter((c) => MediaSource.isTypeSupported(`video/mp4; codecs="${c}"`));
    if (this.destroyed || !codecs.length) return;
    const video = this.video = document.createElement("video");
    video.muted = video.autoplay = video.playsInline = true;
    this.image.after(video);
    const source = new MediaSource();
    const address = URL.createObjectURL(source);
    video.src = address;
    const socket = this.socket = new WebSocket(`${location.origin.replace("http", "ws")}/live/${encodeURIComponent(this.camera.name)}`);
    socket.binaryType = "arraybuffer";

    const queue = [];
    let buffer;
    const feed = () => {
      if (!buffer || buffer.updating || source.readyState !== "open") return;
      try {
        const ranges = buffer.buffered;
        if (ranges.length) {
          const end = ranges.end(ranges.length - 1);
          if (end - video.currentTime > 2 || video.currentTime < ranges.start(0)) video.currentTime = Math.max(ranges.start(0), end - 0.3);
          if (end - ranges.start(0) > 20) return buffer.remove(0, end - 8);
        }
        if (queue.length) buffer.appendBuffer(queue.shift());
      } catch { this.fallBack(); }
    };
    const ask = () => {
      if (source.readyState === "open" && socket.readyState === WebSocket.OPEN) {
        URL.revokeObjectURL(address);
        socket.send(JSON.stringify({ type: "mse", value: codecs.join() }));
      }
    };
    source.addEventListener("sourceopen", ask, { once: true });
    socket.onopen = ask;
    socket.onmessage = ({ data }) => {
      if (typeof data !== "string") { queue.push(data); return feed(); }
      const message = JSON.parse(data);
      if (message.type === "error") return this.fallBack();
      if (message.type !== "mse") return;
      try {
        buffer = source.addSourceBuffer(message.value);
        buffer.mode = "segments";
        buffer.addEventListener("updateend", feed);
      } catch { this.fallBack(); }
    };
    socket.onclose = () => this.fallBack();
    video.onerror = () => this.fallBack();

    let last = 0;
    this.watch = setInterval(() => {   // frames have to keep coming, both to start and to stay
      const time = video.currentTime;
      if (time === last || video.readyState < 2) {
        this.stalled = (this.stalled || 0) + 1;
        if (this.stalled >= 8) this.fallBack();
        return;
      }
      last = time;
      this.stalled = 0;
      if (!this.playing) {
        this.playing = true;
        clearTimeout(this.stillTimer);
        this.element.classList.remove("lost");
        this.element.classList.add("playing");
      }
    }, 1000);
  }

  stopVideo() {
    clearInterval(this.watch);
    this.stalled = 0;
    this.playing = false;
    this.element.classList.remove("playing");
    if (this.socket) { this.socket.onclose = null; this.socket.close(); this.socket = null; }
    if (this.video) { this.video.onerror = null; this.video.removeAttribute("src"); this.video.load(); this.video.remove(); this.video = null; }
  }

  fallBack() {
    if (this.destroyed || !this.socket) return;
    const wasPlaying = this.playing;
    this.stopVideo();
    if (wasPlaying) this.still();
    this.retryTimer = setTimeout(() => this.play(), 10000);
  }
}
