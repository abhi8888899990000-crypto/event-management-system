// Vanilla Canvas implementation of Aceternity SparklesCore visuals
(function () {
  let rafId = null;
  let running = false;

  function createParticles(width, height, density) {
    const area = width * height;
    const count = Math.min(Math.max(Math.round((area / (400 * 400)) * density), 120), 650);
    const list = [];
    for (let i = 0; i < count; i++) {
      const speed = 0.1 + Math.random() * 0.9;
      const angle = Math.random() * Math.PI * 2;
      list.push({
        x: Math.random() * width,
        y: Math.random() * height,
        vx: Math.cos(angle) * speed * 0.35,
        vy: Math.sin(angle) * speed * 0.35,
        r: 0.4 + Math.random() * 0.6,
        alpha: 0.1 + Math.random() * 0.9,
        dAlpha: (Math.random() > 0.5 ? 1 : -1) * (0.006 + Math.random() * 0.015),
      });
    }
    return list;
  }

  function startSparkles() {
    const canvas = document.getElementById("sparklesCanvas");
    const wrapper = document.getElementById("sparklesMotion");
    if (!canvas || !wrapper) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let width = 0;
    let height = 0;
    let particles = [];

    function resize() {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(rect.width, 320);
      height = Math.max(rect.height, 140);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      particles = createParticles(width, height, 1200);
    }

    function drawFrame(animate) {
      ctx.clearRect(0, 0, width, height);
      ctx.fillStyle = "#FFFFFF";
      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        if (animate) {
          p.x += p.vx;
          p.y += p.vy;
          if (p.x < 0) p.x = width;
          else if (p.x > width) p.x = 0;
          if (p.y < 0) p.y = height;
          else if (p.y > height) p.y = 0;

          p.alpha += p.dAlpha;
          if (p.alpha >= 1) {
            p.alpha = 1;
            p.dAlpha = -Math.abs(p.dAlpha);
          } else if (p.alpha <= 0.1) {
            p.alpha = 0.1;
            p.dAlpha = Math.abs(p.dAlpha);
          }
        }
        ctx.globalAlpha = p.alpha;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    }

    window.stopGatherlySparkles();
    resize();
    wrapper.classList.add("loaded");

    if (reducedMotion) {
      drawFrame(false);
      return;
    }

    running = true;
    function tick() {
      if (!running) return;
      drawFrame(true);
      rafId = window.requestAnimationFrame(tick);
    }
    tick();

    if (!canvas.dataset.sparklesBound) {
      canvas.dataset.sparklesBound = "1";
      canvas.addEventListener("click", (e) => {
        const rect = canvas.getBoundingClientRect();
        const cx = e.clientX - rect.left;
        const cy = e.clientY - rect.top;
        for (let k = 0; k < 4; k++) {
          const angle = Math.random() * Math.PI * 2;
          const speed = 0.25 + Math.random() * 0.75;
          particles.push({
            x: cx + (Math.random() - 0.5) * 12,
            y: cy + (Math.random() - 0.5) * 12,
            vx: Math.cos(angle) * speed * 0.4,
            vy: Math.sin(angle) * speed * 0.4,
            r: 0.5 + Math.random() * 0.6,
            alpha: 0.9,
            dAlpha: -0.01,
          });
        }
      });

      window.addEventListener("resize", () => {
        if (running) resize();
      });
    }
  }

  window.stopGatherlySparkles = function () {
    running = false;
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
  };

  window.initGatherlySparkles = startSparkles;
})();
