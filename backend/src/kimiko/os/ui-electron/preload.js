const { contextBridge, ipcRenderer } = require('electron');

// The bridge token is injected by the Python assistant when it launches the UI.
// Exposing only this value keeps the token out of URLs and log files.
contextBridge.exposeInMainWorld('kimikoBridge', {
    token: process.env.KIMIKO_OS_BRIDGE_TOKEN || '',
    closeWindow: () => ipcRenderer.send('close-window')
});
