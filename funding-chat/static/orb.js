// The glass water orb. Orb.level(0..1) makes the wave swell; it settles on its own.
const Orb = (() => {
  const canvas = document.getElementById("water");
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  let gl, uniforms, frame = 0, last = 0, clock = 0, now = 0.1, aim = 0.1, rest = 0.1;
  const vertex = "attribute vec2 a;varying vec2 p;void main(){p=a;gl_Position=vec4(a,0.,1.);}";
  const fragment = `precision highp float;
varying vec2 p;uniform float t,l;
float wave(float x,float s){
  float edge=1.-x*x*.8;
  return .02+edge*((.05+.2*l)*sin(x*2.3+t*1.1+s)+(.02+.13*l)*sin(x*4.7-t*1.7+s*1.6)+.03*l*sin(x*9.+t*3.1));
}
void main(){
  vec2 q=p*1.04;
  float r=pow(pow(abs(q.x),2.45)+pow(abs(q.y),2.45),1./2.45);
  float inside=1.-smoothstep(.975,1.,r);
  float w=wave(q.x,0.),d=q.y-w;
  // night above the water, clear glass below
  float dark=smoothstep(-.12,.34,d);
  vec3 low=mix(vec3(.5,.53,.6),vec3(.97,.98,1.),smoothstep(0.,.75,-d));
  vec3 c=mix(low,vec3(.004,.005,.012),dark);
  float a=mix(mix(.82,.5,smoothstep(0.,.8,-d)),1.,dark);
  // light splitting into colours along the surface
  float fade=smoothstep(1.,.35,abs(q.x)),k=26.-9.*l;
  vec3 s=vec3(exp(-abs(q.y-wave(q.x,.34)+.035)*k),exp(-abs(q.y-wave(q.x,.14))*k),exp(-abs(q.y-wave(q.x,-.12)-.035)*k));
  vec3 s2=vec3(exp(-abs(q.y-wave(q.x,.95)+.05)*34.),exp(-abs(q.y-wave(q.x,.78)+.01)*34.),exp(-abs(q.y-wave(q.x,.6)-.03)*34.));
  vec3 glow=(s*(1.+.5*l)+s2*.55)*fade;
  glow+=vec3(.75,.85,1.)*exp(-abs(d)*7.)*.22*fade*(1.+l);
  c+=glow;a=max(a,clamp(max(glow.r,max(glow.g,glow.b)),0.,1.));
  // rim of the glass
  float rim=smoothstep(.86,1.,r);
  c=mix(c,vec3(1.),rim*rim*(.2+.6*smoothstep(.2,-.8,q.y)));
  c+=vec3(.55,.68,1.)*rim*.35*smoothstep(.45,0.,abs(q.y-w));
  c*=1.-.35*smoothstep(.965,.995,r)*step(q.y,w);
  a=max(a,rim*.85)*inside;
  gl_FragColor=vec4(clamp(c,0.,1.)*a,a);
}`;
  function setup() {
    gl = canvas.getContext("webgl", { alpha: true, antialias: true });
    if (!gl) return false;
    const program = gl.createProgram();
    for (const [kind, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const shader = gl.createShader(kind);
      gl.shaderSource(shader, source); gl.compileShader(shader); gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) { console.warn("Orb shader failed"); return false; }
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const a = gl.getAttribLocation(program, "a");
    gl.enableVertexAttribArray(a); gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0);
    uniforms = { t: gl.getUniformLocation(program, "t"), l: gl.getUniformLocation(program, "l") };
    return true;
  }
  function draw(time) {
    const dt = Math.min((time - last) / 1000, 0.05);
    last = time;
    aim += (rest - aim) * Math.min(1, dt * 2.2);
    now += (aim - now) * Math.min(1, dt * 7);
    clock += dt * (calm.matches ? 0.15 : 0.8 + now * 2.2);
    const scale = Math.min(devicePixelRatio || 1, 2);
    const w = Math.round(canvas.clientWidth * scale), h = Math.round(canvas.clientHeight * scale);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    gl.viewport(0, 0, w, h);
    gl.uniform1f(uniforms.t, clock); gl.uniform1f(uniforms.l, calm.matches ? 0.15 : now);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    frame = requestAnimationFrame(draw);
  }
  let works = null;
  canvas.addEventListener("webglcontextlost", () => { cancelAnimationFrame(frame); frame = 0; works = null; });
  return {
    start() {
      if (works === null) works = setup();
      canvas.parentElement.classList.toggle("plain", !works);
      if (works && !frame) { last = performance.now(); frame = requestAnimationFrame(draw); }
    },
    stop() { cancelAnimationFrame(frame); frame = 0; },
    level(x) { aim = Math.max(aim, Math.min(x, 1)); },
    rest(x) { rest = x; },
  };
})();
