/*
 * CodeAudio decoder and player.
 *
 * Independent implementation of the CodeAudio format described in
 * references/codeaudio-spec.md (MDCT main layer + stochastic background),
 * written from that text. Constants the format fixes (PRNG seed and shifts,
 * bin edges, input limits, the duration tolerance) necessarily equal those of
 * the reference decoder; no other code was taken from the Qwen-SVG samples.
 *
 * Browser: inline it in an SVG <script> inside a CDATA section. On load it
 * finds the audio document (the text of the metadata element with id
 * av-export-audio, or the first g element whose id starts with "audio-"),
 * decodes it, plays it with Web Audio and
 * drives every animation in the document from the audio clock.
 * Root attributes it sets:
 *   data-audio-state    starting | playing | ended | autoplay-blocked | unavailable
 *   data-visual-state   waiting | running | ended
 *   data-playback-time  audio position in seconds, 3 decimals
 *
 * Node: require() it and call decode(text, { DOMParser }) with a DOMParser
 * (for example from jsdom). It returns { rate, samples: Float32Array, duration }.
 */
(function (global) {
  "use strict";

  var AUDIO_NS = "urn:audio-mdct";
  var SVG_NS = "http://www.w3.org/2000/svg";
  var HOPS = [128, 192, 256, 384, 512, 576, 768, 1024, 1152, 1536];
  var BAND_HZ = [0, 150, 300, 500, 800, 1200, 1800, 2500, 3500, 4700, 6200];
  var MAX_CHARS = 2000000;
  var MAX_SAMPLES = 1440000;
  var GROUP_FRAMES = 16;
  var PRNG_SEED = 73421;
  var TEN7 = BigInt(10000000);

  function fail(message) {
    throw new Error("CodeAudio: " + message);
  }

  // Integers: optional minus, no plus, no leading zeros ("-0" reads as 0).
  function strictInt(text, name, lo, hi) {
    if (text === null || !/^-?(0|[1-9][0-9]*)$/.test(text)) fail(name + " is not an integer: " + text);
    var v = Number(text) || 0;
    if (v < lo || v > hi) fail(name + " out of range " + lo + ".." + hi + ": " + text);
    return v;
  }

  function decimal(text, name) {
    if (text === null || !/^[0-9]+(\.[0-9]+)?$/.test(text)) fail(name + " is not a decimal: " + text);
    return Number(text);
  }

  // "12.25s" -> frame index, exact: at * rate / hop must be an integer.
  function frameOf(text, rate, hop, frameCount, name) {
    var m = /^([0-9]+)(?:\.([0-9]{1,7}))?s$/.exec(text || "");
    if (!m) fail(name + " is not a time: " + text);
    var scaled = BigInt(m[1]) * TEN7 + BigInt((m[2] || "").padEnd(7, "0") || "0");
    var num = scaled * BigInt(rate);
    var den = BigInt(hop) * TEN7;
    if (num % den !== BigInt(0)) fail(name + " is not on the frame grid: " + text);
    var t = Number(num / den);
    if (t >= frameCount) fail(name + " is past the last frame: " + text);
    return t;
  }

  function children(el) {
    var out = [];
    for (var n = el.firstChild; n; n = n.nextSibling) {
      if (n.nodeType === 1) out.push(n);
      else if (n.nodeType === 3 && /\S/.test(n.nodeValue)) fail("unexpected text in <" + el.localName + ">");
    }
    return out;
  }

  function expect(el, localName, name) {
    if (el.namespaceURI !== AUDIO_NS || el.localName !== localName) fail(name + " must be <" + localName + "> in " + AUDIO_NS);
  }

  function bandEdges(rate, hop) {
    var hz = BAND_HZ.concat([rate / 2]);
    return hz.map(function (f) {
      return Math.min(hop, Math.max(0, Math.ceil((f * 2 * hop) / rate - 0.5)));
    });
  }

  // Parse and validate the audio document. Returns the track description.
  function parseTrack(text, options) {
    if (typeof text !== "string") fail("input must be a string");
    if (text.length > MAX_CHARS) fail("input longer than " + MAX_CHARS + " characters");
    // Written without the literal markup so this script can sit inside a document that is validated.
    if (/<!(DOCTYPE|ENTITY)/i.test(text)) fail("DOCTYPE and ENTITY declarations are not allowed");
    var Parser = (options && options.DOMParser) || global.DOMParser;
    if (!Parser) fail("no DOMParser available");
    var doc = new Parser().parseFromString(text, "image/svg+xml");
    if (doc.getElementsByTagName("parsererror").length) fail("XML parse error");
    var root = doc.documentElement;
    if (!root || root.namespaceURI !== SVG_NS || root.localName !== "svg") fail("root must be an SVG <svg> element");
    var audios = doc.getElementsByTagNameNS(AUDIO_NS, "audio");
    if (audios.length !== 1) fail("expected exactly one <audio> element, found " + audios.length);
    var audio = audios[0];

    var rate = strictInt(audio.getAttribute("rate"), "rate", 16000, 24000);
    if (rate !== 16000 && rate !== 24000) fail("rate must be 16000 or 24000");
    var samples = strictInt(audio.getAttribute("samples"), "samples", 1, MAX_SAMPLES);
    var dm = /^([0-9]+)(?:\.([0-9]+))?s$/.exec(audio.getAttribute("duration") || "");
    if (!dm) fail("duration is not a time: " + audio.getAttribute("duration"));
    var frac = dm[2] || "";
    var scale = BigInt(10) ** BigInt(frac.length);
    var diff = (BigInt(dm[1]) * scale + BigInt(frac || "0")) * BigInt(rate) - BigInt(samples) * scale;
    if (diff < 0) diff = -diff;
    if (diff * BigInt(1000) > BigInt(2) * scale) fail("duration does not match samples / rate");
    var pm = /^mdct-r(16000|24000)-h([0-9]+)-q9-legacybg$/.exec(audio.getAttribute("profile") || "");
    if (!pm) fail("unknown profile: " + audio.getAttribute("profile"));
    if (Number(pm[1]) !== rate) fail("profile rate does not match rate");
    var hop = Number(pm[2]);
    if (HOPS.indexOf(hop) < 0 || String(hop) !== pm[2]) fail("unsupported hop " + pm[2]);
    var noiseGain = decimal(audio.getAttribute("noiseGain"), "noiseGain");
    if (noiseGain > 2) fail("noiseGain above 2");
    var peak = decimal(audio.getAttribute("peak"), "peak");
    if (peak !== 0 && peak !== 0.99) fail("peak must be 0 or 0.99");
    var frameCount = Math.ceil(samples / hop) + 1;

    var layers = children(audio);
    if (layers.length !== 2) fail("<audio> must have exactly two children");
    expect(layers[0], "g", "first layer");
    expect(layers[1], "g", "second layer");
    if (layers[0].getAttribute("id") !== "mdct-main") fail("first layer must be g#mdct-main");
    if (layers[1].getAttribute("id") !== "stochastic-background") fail("second layer must be g#stochastic-background");

    // Main layer: rows[t] = { gain, q: Int8Array(hop) } for coded frames.
    var edges = [hop / 16, hop / 4, hop / 2, hop];
    var rows = new Map();
    var lastSegment = -1;
    var lastRow = -1;
    children(layers[0]).forEach(function (seg) {
      expect(seg, "g", "segment");
      var s = frameOf(seg.getAttribute("at"), rate, hop, frameCount, "segment at");
      if (s % GROUP_FRAMES !== 0) fail("segment start frame " + s + " is not a multiple of 16");
      if (s <= lastSegment) fail("segment start frames must increase");
      lastSegment = s;
      var gainDb = strictInt(seg.getAttribute("gainDb"), "gainDb", -200, 60);
      children(seg).forEach(function (row) {
        expect(row, "cosine", "row");
        var t = frameOf(row.getAttribute("at"), rate, hop, frameCount, "cosine at");
        if (t < s || t >= s + GROUP_FRAMES) fail("row frame " + t + " is outside its segment");
        if (t <= lastRow) fail("row frames must increase");
        lastRow = t;
        var g = gainDb + strictInt(row.getAttribute("gainOffsetDb"), "gainOffsetDb", -260, 260);
        if (g < -200 || g > 60) fail("row gain " + g + " dB out of range");
        var binsText = row.getAttribute("bins");
        if (!binsText) fail("empty bins");
        var q = new Int8Array(hop);
        var end = 0;
        binsText.split(" ").forEach(function (run) {
          if (!/^[0-9]+:-?[0-9]+(,-?[0-9]+)*$/.test(run)) fail("bad run: " + run);
          var parts = run.split(":");
          var start = strictInt(parts[0], "run start", 0, hop - 1);
          if (start < end) fail("runs overlap or are out of order at " + run);
          var values = parts[1].split(",");
          if (values.length > 16) fail("run longer than 16 values: " + run);
          var limit = hop;
          for (var i = 0; i < edges.length; i++) if (edges[i] > start) { limit = edges[i]; break; }
          if (start + values.length > limit) fail("run crosses the bin edge " + limit + ": " + run);
          values.forEach(function (v, i) {
            q[start + i] = strictInt(v, "coefficient", -9, 9);
          });
          end = start + values.length;
        });
        rows.set(t, { gain: g, q: q });
      });
    });

    // Background layer: 11 bands with dB knots on the frame grid.
    var bandEls = children(layers[1]);
    if (bandEls.length !== 11) fail("expected 11 bands, found " + bandEls.length);
    var lohi = bandEdges(rate, hop);
    var bands = bandEls.map(function (band, b) {
      expect(band, "band", "band");
      var lo = strictInt(band.getAttribute("lo"), "lo", 0, hop);
      var hi = strictInt(band.getAttribute("hi"), "hi", 0, hop);
      if (lo !== lohi[b] || hi !== lohi[b + 1]) fail("band " + b + " must span bins " + lohi[b] + ".." + lohi[b + 1]);
      var knotText = band.getAttribute("knots");
      if (!knotText) fail("band " + b + " has no knots");
      var last = -1;
      var knots = knotText.split(" ").map(function (k) {
        var i = k.lastIndexOf(":");
        if (i < 0) fail("bad knot: " + k);
        var f = frameOf(k.slice(0, i), rate, hop, frameCount, "knot time");
        if (f <= last) fail("knot frames must increase");
        last = f;
        return [f, strictInt(k.slice(i + 1), "knot dB", -120, 10)];
      });
      if (knots[0][0] !== 0) fail("first knot must be at frame 0");
      if (knots[knots.length - 1][0] !== frameCount - 1) fail("last knot must be at frame " + (frameCount - 1));
      return { lo: lo, hi: hi, knots: knots };
    });

    return { rate: rate, samples: samples, hop: hop, frameCount: frameCount, noiseGain: noiseGain,
      peak: peak, rows: rows, bands: bands };
  }

  // dB value of a knot list at frame t (linear in dB between knots).
  function envelope(knots, t) {
    for (var i = 1; i < knots.length; i++) {
      if (t <= knots[i][0]) {
        var f0 = knots[i - 1][0], d0 = knots[i - 1][1];
        return d0 + ((knots[i][1] - d0) * (t - f0)) / (knots[i][0] - f0);
      }
    }
    return knots[knots.length - 1][1];
  }

  // basis_k[j] = w[j] * cos(pi/N * (j + 0.5 + N/2) * (k + 0.5)), cosine by Chebyshev recurrence.
  function makeBasis(hop) {
    var len = 2 * hop;
    var w = new Float64Array(len);
    for (var j = 0; j < len; j++) w[j] = Math.sin((Math.PI * (j + 0.5)) / len);
    var cache = new Map();
    return function (k) {
      var row = cache.get(k);
      if (row) return row;
      row = new Float64Array(len);
      var theta = (Math.PI / hop) * (k + 0.5);
      var phase = theta * (0.5 + hop / 2);
      var twoCos = 2 * Math.cos(theta);
      var prev = Math.cos(phase - theta);
      var cur = Math.cos(phase);
      for (var j = 0; j < len; j++) {
        row[j] = w[j] * cur;
        var next = twoCos * cur - prev;
        prev = cur;
        cur = next;
      }
      cache.set(k, row);
      return row;
    };
  }

  function synthesize(track) {
    var N = track.hop;
    var basis = makeBasis(N);
    var mix = new Float32Array(track.samples + 3 * N);
    var coef = new Float64Array(N);
    var s = PRNG_SEED | 0;
    var sqrt3 = Math.sqrt(3);
    for (var t = 0; t < track.frameCount; t++) {
      coef.fill(0);
      var row = track.rows.get(t);
      if (row) {
        var gain = Math.pow(10, row.gain / 20);
        for (var k = 0; k < N; k++) {
          var q = row.q[k];
          if (q !== 0) {
            var m = Math.abs(q) / 9;
            coef[k] = (q < 0 ? -1 : 1) * gain * m * m;
          }
        }
      }
      for (var b = 0; b < track.bands.length; b++) {
        var band = track.bands[b];
        var db = envelope(band.knots, t);
        var amp = db <= -100 ? 0 : track.noiseGain * Math.pow(10, db / 20) * sqrt3;
        for (var kb = band.lo; kb < band.hi; kb++) {
          if (row && row.q[kb] !== 0) continue;
          s ^= s << 13;
          s ^= s >>> 17;
          s ^= s << 5;
          coef[kb] = amp * ((s >>> 0) / 2147483648 - 1);
        }
      }
      var base = t * N;
      for (var kk = 0; kk < N; kk++) {
        var a = coef[kk];
        if (a === 0) continue;
        var bk = basis(kk);
        for (var j = 0; j < 2 * N; j++) mix[base + j] += a * bk[j];
      }
    }
    var out = mix.slice(N, N + track.samples);
    if (track.peak === 0.99) {
      var max = 0;
      for (var i = 0; i < out.length; i++) max = Math.max(max, Math.abs(out[i]));
      if (max > 0.99) {
        var g = 0.99 / max;
        for (var i2 = 0; i2 < out.length; i2++) out[i2] = out[i2] * g;
      }
    }
    return out;
  }

  function decode(text, options) {
    var track = parseTrack(text, options);
    var samples = synthesize(track);
    return { rate: track.rate, samples: samples, duration: track.samples / track.rate, hop: track.hop };
  }

  // ---------------------------------------------------------------- player

  function audioSource(doc) {
    var meta = doc.getElementById("av-export-audio");
    if (meta) return meta.textContent;
    var groups = doc.getElementsByTagNameNS(SVG_NS, "g");
    for (var i = 0; i < groups.length; i++) {
      var id = groups[i].getAttribute("id") || "";
      if (id.indexOf("audio-") === 0) {
        return '<svg xmlns="' + SVG_NS + '">' + new XMLSerializer().serializeToString(groups[i]) + "</svg>";
      }
    }
    return null;
  }

  function createPlayer(doc) {
    var svg = doc.documentElement;
    var state = { audio: "starting", duration: 0, ctx: null, startAt: 0, running: false };
    var hint = null;

    function setAudio(value) {
      state.audio = value;
      svg.setAttribute("data-audio-state", value);
    }
    function setVisual(value) {
      svg.setAttribute("data-visual-state", value);
    }

    // Put every CSS/Web animation and SMIL timeline at position p seconds.
    function seek(p) {
      var ms = Math.round(p * 1000);
      svg.setAttribute("data-playback-time", (ms / 1000).toFixed(3));
      if (doc.getAnimations) {
        doc.getAnimations().forEach(function (anim) {
          if (anim.playState !== "paused") anim.pause();
          anim.currentTime = ms;
        });
      }
      if (typeof svg.pauseAnimations === "function") {
        svg.pauseAnimations();
        svg.setCurrentTime(ms / 1000);
      }
    }

    function showHint() {
      var vb = svg.viewBox && svg.viewBox.baseVal;
      var w = vb && vb.width ? vb.width : 300;
      var h = vb && vb.height ? vb.height : 150;
      var x0 = vb ? vb.x : 0;
      var y0 = vb ? vb.y : 0;
      var r = Math.max(12, Math.round(Math.min(w, h) * 0.05));
      hint = doc.createElementNS(SVG_NS, "g");
      hint.setAttribute("id", "codeaudio-play-hint");
      hint.setAttribute("transform", "translate(" + Math.round(x0 + w - 2 * r) + " " + Math.round(y0 + h - 2 * r) + ")");
      hint.setAttribute("style", "cursor:pointer");
      var c = doc.createElementNS(SVG_NS, "circle");
      c.setAttribute("r", String(r));
      c.setAttribute("fill", "rgba(0,0,0,0.55)");
      var p = doc.createElementNS(SVG_NS, "path");
      var a = Math.round(r * 0.45);
      p.setAttribute("d", "M" + -Math.round(a * 0.7) + " " + -a + " L" + a + " 0 L" + -Math.round(a * 0.7) + " " + a + " Z");
      p.setAttribute("fill", "#fff");
      hint.appendChild(c);
      hint.appendChild(p);
      svg.appendChild(hint);
    }

    function finish() {
      if (state.audio === "ended") return;
      state.running = false;
      seek(state.duration);
      setAudio("ended");
      setVisual("ended");
    }

    function tick() {
      if (!state.running) return;
      var p = Math.min(Math.max(state.ctx.currentTime - state.startAt, 0), state.duration);
      seek(p);
      if (p >= state.duration && state.ctx.currentTime - state.startAt > state.duration + 0.25) finish();
      else global.requestAnimationFrame(tick);
    }

    function play(buffer) {
      if (hint && hint.parentNode) hint.parentNode.removeChild(hint);
      var src = state.ctx.createBufferSource();
      src.buffer = buffer;
      src.connect(state.ctx.destination);
      src.onended = finish;
      state.startAt = state.ctx.currentTime;
      src.start(state.startAt);
      state.running = true;
      setAudio("playing");
      setVisual("running");
      global.requestAnimationFrame(tick);
    }

    function runWithoutAudio(reason) {
      // No sound: let the visuals play on their own clock.
      setAudio("unavailable");
      svg.setAttribute("data-audio-error", reason);
      if (doc.getAnimations) doc.getAnimations().forEach(function (anim) { anim.play(); });
      if (typeof svg.unpauseAnimations === "function") svg.unpauseAnimations();
      setVisual("running");
    }

    function start() {
      setAudio("starting");
      setVisual("waiting");
      seek(0);
      var text = audioSource(doc);
      if (!text) return runWithoutAudio("no audio track");
      var decoded;
      try {
        decoded = decode(text);
      } catch (err) {
        console.error(err.message);
        return runWithoutAudio("decode failed");
      }
      state.duration = decoded.duration;
      var Ctx = global.AudioContext || global.webkitAudioContext;
      if (!Ctx) return runWithoutAudio("no Web Audio");
      state.ctx = new Ctx();
      var buffer = state.ctx.createBuffer(1, decoded.samples.length, decoded.rate);
      buffer.getChannelData(0).set(decoded.samples);
      var timeout = new Promise(function (resolve) { global.setTimeout(resolve, 700); });
      var resumed = state.ctx.state === "running" ? Promise.resolve() : Promise.race([state.ctx.resume(), timeout]);
      resumed.then(function () {
        if (state.ctx.state === "running") return play(buffer);
        setAudio("autoplay-blocked");
        showHint();
        svg.addEventListener("click", function onClick() {
          svg.removeEventListener("click", onClick);
          state.ctx.resume().then(function () { play(buffer); });
        });
      });
    }

    return { start: start, seek: seek, state: state };
  }

  var api = { decode: decode, parseTrack: parseTrack, bandEdges: bandEdges, createPlayer: createPlayer };

  if (typeof module === "object" && module.exports) {
    module.exports = api;
  } else {
    global.CodeAudio = api;
    var doc = global.document;
    if (doc && doc.documentElement && doc.documentElement.namespaceURI === SVG_NS) {
      var boot = function () {
        api.player = createPlayer(doc);
        global.setTimeout(api.player.start, 0);
      };
      if (doc.readyState === "complete") boot();
      else global.addEventListener("load", boot);
    }
  }
})(typeof window !== "undefined" ? window : globalThis);
