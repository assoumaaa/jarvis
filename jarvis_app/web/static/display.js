const labels = {off:'Microphone off', standby:'Standby', listening:'Listening', thinking:'Thinking', speaking:'Speaking'};
const state = document.getElementById('state');
let mode = 'off', level = 0;
mountHud(() => ({mode, level}));

function show(text) {
  state.textContent = text;
  document.body.dataset.mode = mode; // dim while nothing's happening: it may be on all day
}

// Silk can require a tap even when the page was opened by voice.
const root = document.documentElement;
const expand = document.getElementById('expand');
const fullscreen = root.requestFullscreen || root.webkitRequestFullscreen;
if (fullscreen && document.fullscreenEnabled !== false) {
  expand.hidden = false;
  expand.onclick = async () => {
    try {
      await fullscreen.call(root);
    } catch {
      expand.textContent = 'Full screen unavailable';
      setTimeout(() => { expand.textContent = 'Full screen'; }, 3000);
    }
  };
}

function connect() {
  const socket = new WebSocket('ws://' + location.host + location.pathname.replace(/\/?$/, '/live'));
  socket.onmessage = ({data}) => {
    [mode, level] = JSON.parse(data);
    show(labels[mode]);
  };
  socket.onclose = () => {
    mode = 'off';
    level = 0;
    show('Reconnecting');
    setTimeout(connect, 3000);
  };
}
connect();
