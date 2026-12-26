// Only the trusted local launcher injects a launch token into the page.
window.windowsBackend = async function windowsBackend() {
  const desktop = location.origin === "https://depdf.invalid" && window.depdfDesktop;
  const token = desktop ? "desktop" : document.querySelector('meta[name="depdf-launch"]')?.content;
  if (!token || (!desktop && location.hostname !== "127.0.0.1") || window.AndroidBridge) return null;

  const headers = { "X-Launch": token };
  const files = new Map();
  let closed = false, queue = Promise.resolve();
  const newId = () => crypto.randomUUID().replaceAll("-", "");

  async function request(cmd, data = {}) {
    const put = cmd === "put";
    const res = await fetch((desktop ? "https://api.depdf.invalid" : "") + "/api/v1/" + cmd, {
      method: "POST", mode: desktop ? "cors" : "same-origin", redirect: "error", cache: "no-store",
      headers: put ? { ...headers, "X-File": data.path } : headers,
      body: put ? data.buffer : JSON.stringify(data),
      keepalive: cmd === "cancel",
    });
    if (!res.ok) throw new Error("Local engine unavailable. Reopen the original PDF and retry.");
    if (res.headers.get("Content-Type") === "application/pdf") return { buffer: await res.arrayBuffer() };
    if (res.headers.get("Content-Type") === "image/jpeg") {
      return { ...JSON.parse(res.headers.get("X-Preview")), png: await res.arrayBuffer() };
    }
    const result = await res.json();
    if (result.error) throw new Error(result.error);
    return result;
  }

  const info = await request("init");
  if (info.api !== 1 || info.version !== "1.28.2" || !info.session) return null;
  headers["X-Session"] = info.session;
  const lookup = path => {
    if (!files.has(path)) throw new Error("Reopen the original PDF and retry.");
    return files.get(path);
  };

  async function run({cmd, path, paths, job, ...rest}) {
    if (cmd === "init") return { version: info.version };
    if (cmd === "rm") {
      const result = await request(cmd, {paths: paths.map(p => files.get(p)).filter(Boolean)});
      paths.forEach(p => files.delete(p));
      return result;
    }
    if (cmd === "put") {
      const key = newId();
      await request(cmd, {path: key, buffer: rest.buffer});
      const previous = files.get(path);
      files.set(path, key);
      if (previous) await request("rm", {paths:[previous]});
      return {};
    }
    if (cmd === "job") {
      const input = lookup(job.input), output = job.output && (files.get(job.output) || newId());
      let polling = false;
      const timer = setInterval(async () => {
        if (polling || closed) return;
        polling = true;
        try {
          const { text } = await request("status");
          if (text && !closed) backend.onmessage({data: {type:"status", text}});
        } catch { /* the job request reports failures */ }
        finally { polling = false; }
      }, 350);
      try {
        const result = await request(cmd, { job: { ...job, input, output } });
        if (output) files.set(job.output, output);
        result.report = result.report.replaceAll(input + ".pdf", () => job.input);
        if (output) result.report = result.report.replaceAll(output + ".pdf", () => job.output);
        return result;
      } finally { clearInterval(timer); }
    }
    const result = await request(cmd, { ...rest, path: lookup(path) });
    if (cmd === "get" && rest.discard) files.delete(path);
    return result;
  }

  const backend = {
    postMessage(message) {
      if (closed) throw new Error("Local session closed. Reload to retry.");
      queue = queue.then(async () => {
        if (closed) return;
        let data;
        try { data = { id: message.id, ok: true, ...await run(message) }; }
        catch (err) { data = { id: message.id, ok: false, error: err.message }; }
        if (!closed) backend.onmessage({data});
      });
    },
    async terminate() {
      if (closed) return;
      closed = true;
      window.removeEventListener("pagehide", leave);
      files.clear();
      await request("cancel");
    },
  };
  function leave(event) {
    if (!event.persisted) backend.terminate().catch(() => {});
  }
  window.addEventListener("pagehide", leave);
  return backend;
};

