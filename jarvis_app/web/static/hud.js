function mountHud(source) {
// Draw in a centered 600-unit instrument space, with the signal extending to the edges.
const canvas = document.getElementById('hud'), ctx = canvas.getContext('2d');
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const tau = Math.PI * 2, {sin, cos} = Math;
let voice = 0, energy = 0, phase = 0, attention = 0, lastFrame = 0, halfWidth;
const side = {pos:new Float32Array(0), vel:new Float32Array(0), wave:new Float32Array(0), peak:new Float32Array(0),
  peakVel:new Float32Array(0), hold:new Float32Array(0), heights:new Float32Array(0), age:0, mode:undefined};
function resizeHud() {
  const ratio = Math.min(devicePixelRatio, 2);
  canvas.width = Math.round(canvas.clientWidth * ratio);
  canvas.height = Math.round(canvas.clientHeight * ratio);
  const scale = Math.min(canvas.height / 600, canvas.width / 590);
  halfWidth = canvas.width / (2 * scale);
  ctx.setTransform(scale, 0, 0, scale, canvas.width / 2, canvas.height / 2);
  drawHud(performance.now(), true);
}
function arc(radius, start, length, width, color, dash = []) {
  ctx.beginPath();
  ctx.setLineDash(dash);
  ctx.arc(0, 0, radius, start, start + length);
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.stroke();
  ctx.setLineDash([]);
}
function bloom(radius, color) {
  const gradient = ctx.createRadialGradient(0,0,0,0,0,radius);
  gradient.addColorStop(0,color);
  gradient.addColorStop(1,'transparent');
  ctx.fillStyle = gradient;
  ctx.fillRect(-radius,-radius,radius*2,radius*2);
}
function dial(t) {
  arc(263,0,tau,.65,'#77ddff55',[1,5]);
  arc(234,0,tau,.8,'#61ceff66');
  arc(208,0,tau,1,'#83e5ff88',[2,3]);
  arc(164,0,tau,.7,'#ffd29388');
  for (let i=0; i<4; i++) {
    const a = i*tau/4;
    arc(248,a+.19,1.19,1,'#67d6ff99');
    arc(248,a+.19,.19,3,'#8aebff');
    arc(222,a+t*.11,1.27,4,'#40cafa55');
    arc(222,a+t*.11,.31,4,'#84ecff');
    arc(216,a+t*.11+.36,.9,1,'#99edffcc');
    arc(174,a-t*.17,1.15,2,'#ff9a39aa');
    arc(174,a-t*.17+1.2,.12,3,'#ffe6a5');
    ctx.save();
    ctx.rotate(a);
    ctx.fillStyle='#b4faff';
    ctx.fillRect(-1,-276,2,19);
    ctx.fillRect(-8,-270,16,1);
    ctx.restore();
  }
  for (let i=0;i<180;i++) {
    const a = i*tau/180;
    ctx.save();
    ctx.rotate(a);
    ctx.fillStyle=i%5 ? '#6cdfff77' : '#b4faff';
    ctx.fillRect(-.6,-244,1.2,i%5 ? 4 : 10);
    ctx.fillStyle=i%15 ? '#68dfff99' : '#ffbf67';
    ctx.fillRect(-.9,-202,1.8,3+voice*21+(i%15===0 ? 6 : 0));
    ctx.restore();
  }
}
function listening(t) {
  // A bright ring that breathes around the core: it's your turn to talk.
  if (attention < .01) return;
  ctx.globalAlpha = attention*(.75 + .25*sin(t*5));
  arc(188 + 3*sin(t*5),0,tau,7,'#d6fbff');
  arc(188 + 3*sin(t*5),0,tau,18,'#38c8ff55');
  ctx.globalAlpha = 1;
}
function nucleus(t) {
  ctx.save();
  const size = 1 + .022*sin(t*2) + energy*.115;
  ctx.scale(size,size);
  bloom(194,'#ff580037');
  // Project a twisting shell of luminous latitude lines, with depth-dependent sparks.
  const tilt = .48*sin(t*.53);
  for (let j=0;j<=64;j++) {
    const lat = (j/64-.5)*Math.PI, ring = cos(lat), y = sin(lat);
    ctx.beginPath();
    for (let k=0;k<=160;k++) {
      const a = k*tau/160 + t*.28 + lat*1.6;
      const z = ring*sin(a);
      const ripple = sin(4*a+lat*6+t*1.9)*sin(3*a-lat*4-t);
      const r = 127 + ring*((13+energy*22)*ripple + 6*cos(lat*11-t*2));
      const x = ring*cos(a)*r;
      const h = (y*cos(tilt)-z*sin(tilt))*r;
      ctx.lineTo(x,h);
      if ((k+j)%3===0) {
        const p = .9 + .6*z + .5*ripple;
        ctx.fillStyle = k%7 ? '#ff982eaa' : '#fff3ae';
        ctx.fillRect(x,h,p,p);
      }
    }
    ctx.lineWidth=.68;
    ctx.strokeStyle=j%8 ? '#ff781c60' : '#ffcc72b0';
    ctx.stroke();
  }
  bloom(108,'#ff700077');
  bloom(54,'#ffab54bb');
  bloom(23,'#ffdc92');
  ctx.scale(1,.027);
  bloom(218,'#ffb369');
  ctx.restore();
}
function sidebars(dt, mode, snap) {
  // Side signal bars. Each bar is a small spring chasing how loud he is, plus a ripple of voice
  // energy that rolls outward.
  // Peak caps hold, then fall with gravity; bars sweep in from the dial on first draw.
  const count = Math.max(0, Math.ceil((halfWidth-280)/5));
  if (side.pos.length !== count) {
    const keep = side.pos.length;
    for (const k of ['pos','vel','wave','peak','peakVel','hold']) {
      const next = new Float32Array(count); next.set(side[k].subarray(0, Math.min(keep,count))); side[k] = next;
    }
  }
  if (mode !== side.mode) {
    if (side.mode !== undefined && count) side.wave[0] = Math.min(1.4, side.wave[0] + .9); // ripple on state change
    side.mode = mode;
  }
  side.age += dt;
  const {pos, vel, wave, peak, peakVel, hold} = side;
  // Outward ripple: each slot drifts toward the one nearer the dial, losing a little energy.
  const flow = Math.min(1, dt/22), keepE = Math.pow(.985, dt/16);
  for (let i=count-1;i>0;i--) wave[i] += (wave[i-1]*keepE - wave[i])*flow;
  if (count) wave[0] += (energy - wave[0])*Math.min(1, dt/40);
  const steps = Math.max(1, Math.ceil(dt/8)), h = dt/steps/1000;
  ctx.fillStyle='#66daff99';
  const capColor = '#b4faffaa', edge = halfWidth*.82;
  const heights = side.heights.length === count ? side.heights : (side.heights = new Float32Array(count));
  for (let i=0;i<count;i++) {
    const target = voice + wave[i]*.55;
    if (snap) { pos[i] = target; vel[i] = 0; }
    else for (let s=0;s<steps;s++) { // semi-implicit spring, lightly underdamped for a soft bounce
      vel[i] += (210*(target-pos[i]) - 19*vel[i])*h;
      pos[i] += vel[i]*h;
    }
    const x = 280+i*5, falloff = Math.exp(-(x-280)/176);
    const reveal = snap ? 1 : easeOutBack(Math.min(1, Math.max(0, (side.age - i*7)/520)));
    heights[i] = 1 + reveal*falloff*(3 + 3*sin(x*.12+phase*2) + Math.max(-.2,pos[i])*56);
    // Peak caps: snap up, hold briefly, then accelerate down.
    if (snap || heights[i] >= peak[i]) { peak[i] = heights[i]; peakVel[i] = 0; hold[i] = 260; }
    else if ((hold[i] -= dt) <= 0) { peakVel[i] += 90*dt/1000; peak[i] = Math.max(heights[i], peak[i] - peakVel[i]*dt/16); }
  }
  for (const dir of [-1,1]) {
    ctx.save();
    ctx.scale(dir,1);
    for (let i=0;i<count;i++) {
      const x = 280+i*5;
      ctx.globalAlpha = x > edge ? Math.max(0, 1-(x-edge)/(halfWidth-edge)) : 1;
      ctx.fillRect(x,-heights[i],1.3,heights[i]*2);
    }
    ctx.fillStyle = capColor;
    for (let i=0;i<count;i++) {
      if (peak[i] - heights[i] < 1.5) continue;
      const x = 280+i*5;
      ctx.globalAlpha = (x > edge ? Math.max(0, 1-(x-edge)/(halfWidth-edge)) : 1) * Math.min(1, (peak[i]-heights[i])/4);
      ctx.fillRect(x,-peak[i]-1,1.3,1);
      ctx.fillRect(x,peak[i],1.3,1);
    }
    ctx.fillStyle='#66daff99';
    ctx.restore();
  }
  ctx.globalAlpha = 1;
}
function easeOutBack(t) {
  const c = 1.4;
  return 1 + (c+1)*Math.pow(t-1,3) + c*Math.pow(t-1,2);
}
function drawHud(now, force=false) {
  const dt = Math.min(100,now-lastFrame);
  if (!force && dt < 12) return; // ~60fps, capped on high-refresh displays
  lastFrame = now;
  const {mode, level} = source();
  voice = level * .008;
  const target = reduced.matches ? 0 : Math.min(1, level/100);
  energy += (target-energy)*(1-Math.pow(target>energy ? .45 : .84, dt/33)); // frame-rate independent
  if (!reduced.matches) phase += dt*.001*(1+energy*2+(mode==='thinking' ? 2 : 0));
  attention += ((mode==='listening') - attention) * (reduced.matches ? 1 : Math.min(1, dt/200));
  ctx.clearRect(-halfWidth,-310,halfWidth*2,620);
  ctx.globalCompositeOperation='lighter';
  bloom(303,'#008cde22');
  sidebars(dt, mode, reduced.matches);
  dial(phase);
  listening(phase);
  nucleus(phase);
}
function animate(now) {
  if (reduced.matches) return;
  drawHud(now);
  requestAnimationFrame(animate);
}
resizeHud();
new ResizeObserver(resizeHud).observe(canvas);
reduced.onchange = () => {
  energy = 0;
  resizeHud();
  if (!reduced.matches) requestAnimationFrame(animate);
};
requestAnimationFrame(animate);
}
