// background.js
const API = "http://127.0.0.1:8765";
const post = (path, body = "") =>
    fetch(API + path, {
        method: "POST",
        headers: { "Content-Type": "text/plain; charset=utf-8" },
        body,
    }).catch(() => { });

chrome.runtime.onInstalled.addListener(() => {
    chrome.contextMenus.create({
        id: "tts-read", title: "Leer en voz alta", contexts: ["selection"],
    });
});

chrome.contextMenus.onClicked.addListener((info) => {
    if (info.menuItemId === "tts-read" && info.selectionText) post("/read", info.selectionText);
});

chrome.commands.onCommand.addListener(async (cmd) => {
    if (cmd === "toggle") return post("/toggle");
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab) return;
    const res = await chrome.scripting.executeScript({
        target: { tabId: tab.id, allFrames: true },
        func: () => String(window.getSelection()),
    });
    const text = res.map((r) => r.result || "").sort((a, b) => b.length - a.length)[0];
    if (text) post("/read", text); else post("/toggle");
});