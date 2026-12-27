if (location.origin === "https://depdf.invalid" && top === self) {
  async function post(action, body, headers) {
    const res = await fetch("https://api.depdf.invalid/desktop/" + action, {method:"POST", body, headers});
    if (!res.ok) throw new Error("Could not save. Check folder permissions and free space.");
    return res.text();
  }
  window.depdfDesktop = Object.freeze({
    caption: hex => post("caption/" + hex.slice(1)).catch(() => {}),
    version: () => post("version"),
    checkUpdate: () => post("update"),
    downloadUpdate: version => post("download/" + version),
    updateProgress: () => post("progress"),
    installUpdate: () => post("install"),
    pick: () => post("pick").catch(() => null),
    save: (blob, name) => post("save", blob, {"X-Name":encodeURIComponent(name)})
  });
}
