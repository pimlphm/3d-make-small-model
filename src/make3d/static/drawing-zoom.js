export function drawingZoomMarkup(paper, originalId) {
  return '<div class="sheet-zoom"><div class="sheet-zoom-controls" role="group" aria-label="图纸缩放">' +
    '<button type="button" data-zoom="out" aria-label="缩小">−</button>' +
    '<output data-zoom="level">100%</output><button type="button" data-zoom="in" aria-label="放大">＋</button>' +
    '<button type="button" data-zoom="reset">适应图幅</button><button type="button" data-zoom="fullscreen">全屏查看</button>' +
    '<a id="'+originalId+'" target="_blank" rel="noopener">打开 SVG</a></div>' +
    '<div class="sheet-zoom-stage" tabindex="0" aria-label="可缩放图纸，滚轮缩放、拖动平移">'+paper+'</div></div>';
}

export function mountDrawingZoom(host, {canPan=()=>true}={}) {
  const stage = host.querySelector('.sheet-zoom-stage'), paper = stage.firstElementChild;
  const control = name => host.querySelector('[data-zoom="'+name+'"]');
  const listeners = new AbortController();
  const signal = listeners.signal;
  let scale=1, x=0, y=0, width=0, height=0, stageWidth=0, stageHeight=0, gesture, lastPan=-Infinity;
  const clamp = (value,content,viewport) => content <= viewport ? (viewport-content)/2
    : Math.max(viewport-content,Math.min(0,value));

  function apply() {
    x=clamp(x,width*scale,stageWidth);
    y=clamp(y,height*scale,stageHeight);
    paper.style.transform = `translate(${x}px,${y}px) scale(${scale})`;
    control('level').textContent = Math.round(scale*100)+'%';
    control('in').disabled = scale >= 8;
    control('out').disabled = scale <= 1;
    stage.toggleAttribute('data-zoomed',scale > 1);
  }
  function resize() {
    const u = width ? (stageWidth/2-x)/(width*scale) : .5;
    const v = height ? (stageHeight/2-y)/(height*scale) : .5;
    stageWidth = stage.clientWidth;
    stageHeight = stage.clientHeight;
    width = Math.min(stageWidth,stageHeight*420/297);
    height = width*297/420;
    paper.style.width = width+'px';
    paper.style.height = height+'px';
    x = stageWidth/2-u*width*scale;
    y = stageHeight/2-v*height*scale;
    apply();
  }
  function reset() {
    scale=1;
    x=(stageWidth-width)/2;
    y=(stageHeight-height)/2;
    apply();
  }
  function zoom(factor, px=stageWidth/2, py=stageHeight/2) {
    const next = Math.min(8,Math.max(1,scale*factor));
    const change = next/scale;
    x = px-(px-x)*change;
    y = py-(py-y)*change;
    scale=next;
    apply();
  }
  const isExpanded = () => document.fullscreenElement === host || host.classList.contains('sheet-zoom-expanded');
  function syncFullScreen() {
    control('fullscreen').textContent = isExpanded() ? '退出全屏' : '全屏查看';
    control('fullscreen').setAttribute('aria-pressed',String(isExpanded()));
    if (host.isConnected) stage.focus({preventScroll:true});
  }
  async function fullscreen() {
    if (document.fullscreenElement === host) {
      await document.exitFullscreen().catch(()=>{});
    } else if (host.classList.contains('sheet-zoom-expanded')) {
      host.classList.remove('sheet-zoom-expanded');
    } else {
      if (host.requestFullscreen) {
        try {await host.requestFullscreen();} catch {host.classList.add('sheet-zoom-expanded');}
      } else host.classList.add('sheet-zoom-expanded');
    }
    syncFullScreen();
  }

  control('in').onclick = () => zoom(1.25);
  control('out').onclick = () => zoom(.8);
  control('reset').onclick = reset;
  control('fullscreen').onclick = fullscreen;
  document.addEventListener('fullscreenchange', () => {
    if (document.fullscreenElement === host || control('fullscreen').getAttribute('aria-pressed') === 'true') {
      syncFullScreen();
    }
  }, {signal});
  stage.addEventListener('wheel',event=>{
    if (!(event.deltaY < 0 || scale > 1)) return;
    event.preventDefault();
    const bounds=stage.getBoundingClientRect();
    const delta=event.deltaY*(event.deltaMode === 1 ? 14 : event.deltaMode === 2 ? stageHeight : 1);
    zoom(Math.exp(-Math.max(-160,Math.min(160,delta))*.003),event.clientX-bounds.left,event.clientY-bounds.top);
  },{passive:false,signal});
  stage.addEventListener('pointerdown',event=>{
    if (event.button !== 0 || scale <= 1 || !canPan() || event.target.closest('button')) return;
    gesture={id:event.pointerId, clientX:event.clientX, clientY:event.clientY, x, y, active:false};
  },{signal});
  stage.addEventListener('pointermove',event=>{
    if (!gesture || gesture.id !== event.pointerId) return;
    const dx=event.clientX-gesture.clientX, dy=event.clientY-gesture.clientY;
    if (!gesture.active && Math.hypot(dx,dy)<4) return;
    if (!gesture.active) stage.setPointerCapture(event.pointerId);
    gesture.active=true;
    stage.classList.add('sheet-zoom-panning');
    x=gesture.x+dx;
    y=gesture.y+dy;
    apply();
  },{signal});
  function release(event) {
    if (!gesture || gesture.id !== event.pointerId) return;
    if (gesture.active) lastPan=performance.now();
    gesture=undefined;
    stage.classList.remove('sheet-zoom-panning');
  }
  for (const name of ['pointerup','pointercancel','lostpointercapture']) stage.addEventListener(name,release,{signal});
  stage.addEventListener('pointerleave',event=>{if (!gesture?.active) release(event);},{signal});
  stage.addEventListener('click',event=>{
    if (performance.now()-lastPan<180) {
      event.preventDefault();
      event.stopPropagation();
    }
  },{capture:true,signal});
  stage.addEventListener('keydown',event=>{
    if (event.key === '+' || event.key === '=') zoom(1.25);
    else if (event.key === '-') zoom(.8);
    else if (event.key === '0') reset();
    else if (scale > 1 && event.key.startsWith('Arrow')) {
      if (event.key === 'ArrowLeft') x+=40;
      if (event.key === 'ArrowRight') x-=40;
      if (event.key === 'ArrowUp') y+=40;
      if (event.key === 'ArrowDown') y-=40;
      apply();
    } else return;
    event.preventDefault();
  },{signal});
  host.addEventListener('keydown',event=>{
    if (event.key === 'Escape' && host.classList.contains('sheet-zoom-expanded')) fullscreen();
  },{signal});
  paper.querySelector('img').draggable=false;
  const observer = new ResizeObserver(resize);
  observer.observe(stage);
  resize();
  return {reset,destroy:()=>{
    observer.disconnect();
    listeners.abort();
    if (document.fullscreenElement === host) document.exitFullscreen().catch(()=>{});
    host.classList.remove('sheet-zoom-expanded');
  }};
}
