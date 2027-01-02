(() => {
  "use strict";

  const VIEWS = [
    {
      code: "01_STUDIO",
      chrome: "OPENGACHA // 03 3D STUDIO — ELLEN JOE",
      title: "01 // 3D Studio",
      src: "media/screenshots/viewer_3d.png",
      alt: "OpenGacha Native OpenGL 3D Viewer rendering a rigged character with toon shading and animation timeline",
      caption: "Built-in OpenGL 3D Studio — GPU skeletal skinning, blend-shape morphs, toon presets, skybox dome, weapon toggles, and animation playback.",
    },
    {
      code: "02_ENDFIELD",
      chrome: "OPENGACHA // ARKNIGHTS: ENDFIELD — PURE RUST",
      title: "02 // Endfield Studio",
      src: "media/screenshots/endfield_studio.png",
      alt: "Arknights: Endfield Studio showing 13 categorized asset sections, operator portraits, and pure-Rust VFS inspector",
      caption: "Arknights: Endfield Studio — 100% pure-Rust blc v5 VFS engine with 13 unified categories, SparkBuffer tables, ACL v2 animations, and operator portraits.",
    },
    {
      code: "03_CATALOG",
      chrome: "OPENGACHA // 01 BASIC — ZZZ CATALOG",
      title: "03 // ZZZ Catalog",
      src: "media/screenshots/basic_mode.png",
      alt: "Zenless Zone Zero Basic Mode character catalog with portraits, outfits, and export inspector",
      caption: "ZZZ Asset Catalog — portraits, outfits, category filters, stats, and one-click export inspector across every playable and boss rig.",
    },
    {
      code: "04_HSR",
      chrome: "OPENGACHA // HSR STUDIO — SCHEMA V3",
      title: "04 // HSR Studio",
      src: "media/screenshots/hsr_studio.png",
      alt: "Honkai: Star Rail Studio showing categorized sidebar, asset index, and export panel",
      caption: "Honkai: Star Rail Studio — Schema v3 categorization, chapter-grouped stages, portraits, and isolated HSR config.",
    },
    {
      code: "05_LAUNCHER",
      chrome: "OPENGACHA // LAUNCHER HUB — MODULE REGISTRY",
      title: "05 // Launcher Hub",
      src: "media/screenshots/launcher.png",
      alt: "OpenGacha Launcher showing registered games, Endfield wordmark logo, component installer, and studio launch controls",
      caption: "OpenIV-style Launcher Hub — isolated per-game modules, official game artwork, on-demand Rust engine deployment, and instant studio switching.",
    },
    {
      code: "06_ARCHIVES",
      chrome: "OPENGACHA // 02 ARCHIVES — CONTAINER TREE",
      title: "06 // Archives",
      src: "media/screenshots/advanced_mode.png",
      alt: "Zenless Zone Zero Archives Mode showing bundle tree, Wwise audio browser, and inspector",
      caption: "Archives Explorer — direct container tree traversal, raw asset inspection, and mapped Wwise WEM/PCK audio browser.",
    },
  ];

  // Preload alternate screenshots silently for instant mode switching
  VIEWS.slice(1).forEach((v) => {
    const pre = new Image();
    pre.src = v.src;
  });

  const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---------- 0. Mouse-Reactive Endfield Cybercore Node Constellation ----------
  function initNodeCanvas() {
    const canvas = document.getElementById("bg-nodes");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let width = 0;
    let height = 0;
    let dpr = 1;
    let nodes = [];
    let rafId = 0;
    let running = true;

    const pointer = { x: -9999, y: -9999, nx: 0, ny: 0, lnx: 0, lny: 0, active: false };
    const LINK_DIST = 148;
    const CURSOR_DIST = 200;

    const seedNodes = () => {
      const count = width < 768 ? 42 : 82;
      nodes = Array.from({ length: count }, (_, i) => {
        const z = 0.35 + Math.random() * 0.9;
        return {
          x: Math.random() * width,
          y: Math.random() * height,
          vx: (Math.random() - 0.5) * 0.28 * z,
          vy: (Math.random() - 0.5) * 0.28 * z,
          z,
          accent: i % 9 === 0,
          square: i % 3 === 0,
          size: z > 0.95 ? 2.6 : 1.7,
        };
      });
    };

    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      seedNodes();
    };

    const drawFrame = () => {
      ctx.clearRect(0, 0, width, height);

      pointer.lnx += (pointer.nx - pointer.lnx) * 0.06;
      pointer.lny += (pointer.ny - pointer.lny) * 0.06;

      // Project nodes with subtle depth-scaled camera parallax
      const projected = nodes.map((n) => {
        if (!prefersReduced) {
          n.x += n.vx;
          n.y += n.vy;

          // Gentle kinetic attraction toward mouse cursor
          if (pointer.active) {
            const dx = pointer.x - (n.x - pointer.lnx * 24 * n.z);
            const dy = pointer.y - (n.y - pointer.lny * 24 * n.z);
            const d2 = dx * dx + dy * dy;
            if (d2 > 225 && d2 < CURSOR_DIST * CURSOR_DIST) {
              const d = Math.sqrt(d2);
              const pull = (1 - d / CURSOR_DIST) * 0.018 * n.z;
              n.x += (dx / d) * pull * 6;
              n.y += (dy / d) * pull * 6;
            }
          }

          if (n.x < -32) n.x = width + 32;
          else if (n.x > width + 32) n.x = -32;
          if (n.y < -32) n.y = height + 32;
          else if (n.y > height + 32) n.y = -32;
        }

        return {
          x: n.x - pointer.lnx * 24 * n.z,
          y: n.y - pointer.lny * 24 * n.z,
          z: n.z,
          accent: n.accent,
          square: n.square,
          size: n.size,
        };
      });

      // Inter-node hairline constellation links
      ctx.lineWidth = 0.85;
      for (let i = 0; i < projected.length; i++) {
        const a = projected[i];
        for (let j = i + 1; j < projected.length; j++) {
          const b = projected[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const d2 = dx * dx + dy * dy;
          if (d2 >= LINK_DIST * LINK_DIST) continue;
          const alpha = (1 - Math.sqrt(d2) / LINK_DIST) * 0.16;
          let nearCursor = false;
          if (pointer.active) {
            const mx = (a.x + b.x) * 0.5 - pointer.x;
            const my = (a.y + b.y) * 0.5 - pointer.y;
            if (mx * mx + my * my < CURSOR_DIST * CURSOR_DIST) nearCursor = true;
          }
          ctx.strokeStyle = nearCursor
            ? `rgba(245, 216, 0, ${(alpha * 1.9).toFixed(3)})`
            : `rgba(236, 236, 232, ${alpha.toFixed(3)})`;
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
        }
      }

      // Live tactical cursor tether lines
      if (pointer.active && !prefersReduced) {
        for (let i = 0; i < projected.length; i++) {
          const p = projected[i];
          const dx = pointer.x - p.x;
          const dy = pointer.y - p.y;
          const d2 = dx * dx + dy * dy;
          if (d2 >= CURSOR_DIST * CURSOR_DIST) continue;
          const tAlpha = (1 - Math.sqrt(d2) / CURSOR_DIST) * 0.28;
          ctx.strokeStyle = `rgba(245, 216, 0, ${tAlpha.toFixed(3)})`;
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(pointer.x, pointer.y);
          ctx.stroke();
        }
      }

      // Render round & Endfield square micro-nodes
      for (let i = 0; i < projected.length; i++) {
        const p = projected[i];
        let alpha = 0.22 + p.z * 0.28;
        let isLit = p.accent;
        if (pointer.active) {
          const dx = pointer.x - p.x;
          const dy = pointer.y - p.y;
          if (dx * dx + dy * dy < CURSOR_DIST * CURSOR_DIST) {
            isLit = true;
            alpha = Math.min(0.92, alpha + 0.3);
          }
        }
        ctx.fillStyle = isLit
          ? `rgba(245, 216, 0, ${alpha.toFixed(3)})`
          : `rgba(236, 236, 232, ${alpha.toFixed(3)})`;
        if (p.square) {
          const s = p.size + 1;
          ctx.fillRect(p.x - s * 0.5, p.y - s * 0.5, s, s);
        } else {
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.size * 0.65, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    };

    const loop = () => {
      if (!running) return;
      drawFrame();
      rafId = requestAnimationFrame(loop);
    };

    resize();
    if (prefersReduced) {
      drawFrame();
      window.addEventListener("resize", () => {
        resize();
        drawFrame();
      });
      return;
    }

    window.addEventListener("resize", resize);
    window.addEventListener(
      "pointermove",
      (e) => {
        if (e.pointerType === "touch") return;
        pointer.active = true;
        pointer.x = e.clientX;
        pointer.y = e.clientY;
        pointer.nx = e.clientX / Math.max(1, width) - 0.5;
        pointer.ny = e.clientY / Math.max(1, height) - 0.5;
      },
      { passive: true }
    );
    window.addEventListener("pointerleave", () => {
      pointer.active = false;
      pointer.nx = 0;
      pointer.ny = 0;
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        running = false;
        if (rafId) cancelAnimationFrame(rafId);
        rafId = 0;
      } else if (!running) {
        running = true;
        rafId = requestAnimationFrame(loop);
      }
    });

    rafId = requestAnimationFrame(loop);
  }

  initNodeCanvas();

  // ---------- 1. Interactive Tilted 3D UI Deck ----------
  const stageWrap = document.getElementById("stage-wrap");
  const deck = document.getElementById("tilted-deck");
  const sheen = deck ? deck.querySelector(".deck-sheen") : null;

  if (stageWrap && deck && !prefersReduced) {
    const getBaseAngles = () =>
      window.innerWidth <= 768
        ? { rx: 8, ry: -4, rz: 0.4 }
        : { rx: 14, ry: -10, rz: 1.2 };

    let base = getBaseAngles();
    let targetRx = base.rx;
    let targetRy = base.ry;
    let targetRz = base.rz;
    let curRx = base.rx;
    let curRy = base.ry;
    let curRz = base.rz;
    let pointerActive = false;
    let scrollFactor = 0;
    let rafId = 0;

    const applyTransform = () => {
      const rx = curRx - scrollFactor * (window.innerWidth <= 768 ? 3 : 6.5);
      deck.style.transform =
        `rotateX(${rx.toFixed(2)}deg) rotateY(${curRy.toFixed(2)}deg) rotateZ(${curRz.toFixed(2)}deg)`;
    };

    const tick = () => {
      curRx += (targetRx - curRx) * 0.11;
      curRy += (targetRy - curRy) * 0.11;
      curRz += (targetRz - curRz) * 0.11;
      applyTransform();
      if (
        Math.abs(targetRx - curRx) > 0.02 ||
        Math.abs(targetRy - curRy) > 0.02 ||
        Math.abs(targetRz - curRz) > 0.02
      ) {
        rafId = requestAnimationFrame(tick);
      } else {
        rafId = 0;
      }
    };

    const kick = () => {
      if (!rafId) rafId = requestAnimationFrame(tick);
    };

    stageWrap.addEventListener("pointermove", (e) => {
      if (e.pointerType === "touch") return;
      pointerActive = true;
      const rect = stageWrap.getBoundingClientRect();
      const nx = (e.clientX - rect.left) / rect.width - 0.5;
      const ny = (e.clientY - rect.top) / rect.height - 0.5;
      targetRy = base.ry + nx * 12;
      targetRx = base.rx - ny * 8;
      targetRz = base.rz - nx * 1.4;
      if (sheen) {
        sheen.style.setProperty("--sheen-x", `${((nx + 0.5) * 100).toFixed(1)}%`);
        sheen.style.setProperty("--sheen-y", `${((ny + 0.5) * 100).toFixed(1)}%`);
      }
      kick();
    });

    stageWrap.addEventListener("pointerleave", () => {
      pointerActive = false;
      targetRx = base.rx;
      targetRy = base.ry;
      targetRz = base.rz;
      if (sheen) {
        sheen.style.setProperty("--sheen-x", "32%");
        sheen.style.setProperty("--sheen-y", "20%");
      }
      kick();
    });

    window.addEventListener(
      "scroll",
      () => {
        const p = Math.min(1, Math.max(0, window.scrollY / 680));
        scrollFactor = p;
        if (!pointerActive && !rafId) applyTransform();
        else kick();
      },
      { passive: true }
    );

    window.addEventListener("resize", () => {
      base = getBaseAngles();
      if (!pointerActive) {
        targetRx = base.rx;
        targetRy = base.ry;
        targetRz = base.rz;
      }
      kick();
    });
  }

  // ---------- 2. Showcase Switcher & Lightbox ----------
  let activeIndex = 0;
  const heroImg = document.getElementById("hero-screen-img");
  const chromeLbl = document.getElementById("deck-chrome-label");
  const captionEl = document.getElementById("showcase-caption");
  const modeCodeEl = document.getElementById("stage-mode-code");
  const tabs = Array.from(document.querySelectorAll(".sw-tab"));

  const lightbox = document.getElementById("lightbox");
  const lbImg = document.getElementById("lightbox-img");
  const lbTitle = document.getElementById("lightbox-title");
  const lbCaption = document.getElementById("lightbox-caption");

  const setView = (idx) => {
    const next = (idx + VIEWS.length) % VIEWS.length;
    activeIndex = next;
    const v = VIEWS[next];

    tabs.forEach((t, i) => {
      const sel = i === next;
      t.classList.toggle("is-active", sel);
      t.setAttribute("aria-selected", sel ? "true" : "false");
    });

    if (heroImg) {
      if (prefersReduced) {
        heroImg.src = v.src;
        heroImg.alt = v.alt;
      } else {
        heroImg.classList.add("is-swapping");
        setTimeout(() => {
          heroImg.src = v.src;
          heroImg.alt = v.alt;
          heroImg.classList.remove("is-swapping");
        }, 110);
      }
    }
    if (chromeLbl) chromeLbl.textContent = v.chrome;
    if (captionEl) captionEl.textContent = v.caption;
    if (modeCodeEl) modeCodeEl.textContent = `MODE // ${v.code}`;

    if (lightbox && !lightbox.hidden) syncLightbox();
  };

  const syncLightbox = () => {
    const v = VIEWS[activeIndex];
    if (lbImg) {
      lbImg.src = v.src;
      lbImg.alt = v.alt;
    }
    if (lbTitle) lbTitle.textContent = v.title;
    if (lbCaption) lbCaption.textContent = v.caption;
  };

  const openLightbox = () => {
    if (!lightbox) return;
    syncLightbox();
    lightbox.hidden = false;
    document.body.style.overflow = "hidden";
    const closeBtn = document.getElementById("lb-close");
    if (closeBtn) closeBtn.focus();
  };

  const closeLightbox = () => {
    if (!lightbox || lightbox.hidden) return;
    lightbox.hidden = true;
    document.body.style.overflow = "";
  };

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const idx = Number(tab.dataset.view);
      if (!Number.isNaN(idx)) setView(idx);
    });
  });

  document.getElementById("deck-open-lightbox")?.addEventListener("click", openLightbox);
  document.getElementById("expand-lightbox-btn")?.addEventListener("click", openLightbox);
  document.getElementById("lb-close")?.addEventListener("click", closeLightbox);
  document.getElementById("lightbox-backdrop")?.addEventListener("click", closeLightbox);
  document.getElementById("lb-prev")?.addEventListener("click", () => setView(activeIndex - 1));
  document.getElementById("lb-next")?.addEventListener("click", () => setView(activeIndex + 1));

  document.addEventListener("keydown", (e) => {
    if (!lightbox || lightbox.hidden) return;
    if (e.key === "Escape") closeLightbox();
    else if (e.key === "ArrowLeft") setView(activeIndex - 1);
    else if (e.key === "ArrowRight") setView(activeIndex + 1);
  });

  // ---------- 3. Scroll Reveal & Benchmark Bars ----------
  const reveals = document.querySelectorAll(".reveal");
  const benchList = document.getElementById("bench-list");

  const animateBars = () => {
    document.querySelectorAll(".bench-fill").forEach((bar) => {
      const target = bar.dataset.width || "0";
      bar.style.width = `${target}%`;
    });
  };

  if (prefersReduced || !("IntersectionObserver" in window)) {
    reveals.forEach((el) => el.classList.add("is-visible"));
    animateBars();
  } else {
    const revObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            revObserver.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12, rootMargin: "0px 0px -32px 0px" }
    );
    reveals.forEach((el) => revObserver.observe(el));

    if (benchList) {
      const barObserver = new IntersectionObserver(
        (entries) => {
          if (entries.some((e) => e.isIntersecting)) {
            animateBars();
            barObserver.disconnect();
          }
        },
        { threshold: 0.18 }
      );
      barObserver.observe(benchList);
    }
  }

  // ---------- 4. OS Detection & Live Release Metadata ----------
  const ua = `${navigator.userAgentData?.platform || ""} ${navigator.platform || ""} ${navigator.userAgent || ""}`.toLowerCase();
  const detectedOs = ua.includes("win") ? "windows" : ua.includes("linux") ? "linux" : null;

  if (detectedOs) {
    const card = document.querySelector(`.dl-card[data-os="${detectedOs}"]`);
    if (card) {
      card.classList.add("is-recommended");
      const badge = card.querySelector(".dl-detected");
      if (badge) badge.hidden = false;
    }
  }

  const heroBtn = document.getElementById("hero-download-btn");
  const heroLabel = document.getElementById("hero-download-label");
  const applyReleaseLinks = (tag, winAsset, linuxAsset, shaAsset) => {
    document.querySelectorAll("[data-release-tag]").forEach((el) => (el.textContent = tag));
    document.querySelectorAll("[data-release-tag-upper]").forEach((el) => (el.textContent = tag.toUpperCase()));

    if (winAsset) {
      document.querySelectorAll("[data-win-url]").forEach((a) => (a.href = winAsset.browser_download_url));
      document.querySelectorAll("[data-win-name]").forEach((el) => (el.textContent = winAsset.name));
    }
    if (linuxAsset) {
      document.querySelectorAll("[data-linux-url]").forEach((a) => (a.href = linuxAsset.browser_download_url));
      document.querySelectorAll("[data-linux-name]").forEach((el) => (el.textContent = linuxAsset.name));
    }
    if (shaAsset) {
      document.querySelectorAll("[data-sha-url]").forEach((a) => (a.href = shaAsset.browser_download_url));
    }

    if (heroBtn && heroLabel) {
      if (detectedOs === "windows" && winAsset) {
        heroBtn.href = winAsset.browser_download_url;
        heroLabel.textContent = `Download ${tag} (.exe)`;
      } else if (detectedOs === "linux" && linuxAsset) {
        heroBtn.href = linuxAsset.browser_download_url;
        heroLabel.textContent = `Download ${tag} (AppImage)`;
      } else {
        heroLabel.textContent = `Download ${tag}`;
      }
    }
  };

  // Seed default hero button label for v2.7.0 immediately
  applyReleaseLinks(
    "v2.7.0",
    {
      name: "OpenGacha-2.7.0-x86_64.exe",
      browser_download_url: "https://github.com/bcan77/OpenGacha/releases/download/v2.7.0/OpenGacha-2.7.0-x86_64.exe",
    },
    {
      name: "OpenGacha-2.7.0-x86_64.AppImage",
      browser_download_url: "https://github.com/bcan77/OpenGacha/releases/download/v2.7.0/OpenGacha-2.7.0-x86_64.AppImage",
    },
    {
      name: "SHA256SUMS.txt",
      browser_download_url: "https://github.com/bcan77/OpenGacha/releases/download/v2.7.0/SHA256SUMS.txt",
    }
  );

  // Best-effort evergreen release & live download count sync (silent fallback on offline/rate-limit)
  const totalDlEl = document.querySelector("[data-downloads-total]");
  const winDlEl = document.querySelector("[data-downloads-win]");
  const linuxDlEl = document.querySelector("[data-downloads-linux]");
  const releasesCountEl = document.querySelector("[data-releases-count]");
  const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), 4000) : 0;
  fetch("https://api.github.com/repos/bcan77/OpenGacha/releases?per_page=100", {
    headers: { Accept: "application/vnd.github+json" },
    signal: ctrl?.signal,
  })
    .then((r) => (r.ok ? r.json() : null))
    .then((releases) => {
      if (!Array.isArray(releases)) return;
      const published = releases.filter((r) => r && !r.draft);
      const latest = published.find((r) => !r.prerelease) || published[0];
      if (latest && latest.tag_name && Array.isArray(latest.assets)) {
        const win = latest.assets.find((a) => a.name.endsWith(".exe"));
        const linux = latest.assets.find((a) => a.name.endsWith(".AppImage"));
        const sha = latest.assets.find((a) => a.name === "SHA256SUMS.txt");
        applyReleaseLinks(latest.tag_name, win, linux, sha);
      }

      let totalDownloads = 0;
      let winDownloads = 0;
      let linuxDownloads = 0;
      const binRe = /\.(exe|appimage|zip|tar\.gz|msi|msix)$/i;
      const winRe = /\.(exe|msi|msix)$/i;
      const linuxRe = /\.appimage$/i;
      for (const rel of published) {
        if (!Array.isArray(rel.assets)) continue;
        for (const asset of rel.assets) {
          if (!asset || typeof asset.name !== "string") continue;
          const count = Number(asset.download_count) || 0;
          if (!binRe.test(asset.name)) continue;
          totalDownloads += count;
          if (winRe.test(asset.name)) winDownloads += count;
          else if (linuxRe.test(asset.name)) linuxDownloads += count;
        }
      }

      if (totalDownloads > 0) {
        if (totalDlEl) totalDlEl.textContent = totalDownloads.toLocaleString("en-US");
        if (winDlEl) winDlEl.textContent = winDownloads.toLocaleString("en-US");
        if (linuxDlEl) linuxDlEl.textContent = linuxDownloads.toLocaleString("en-US");
        if (releasesCountEl) releasesCountEl.textContent = published.length.toLocaleString("en-US");
      }
    })
    .catch(() => {})
    .finally(() => {
      if (timer) clearTimeout(timer);
    });

  // ---------- 5. Copy Launch Command ----------
  const copyBtn = document.getElementById("copy-cmd-btn");
  const cmdEl = document.getElementById("source-cmd");
  if (copyBtn && cmdEl) {
    copyBtn.addEventListener("click", async () => {
      const text = cmdEl.textContent.trim();
      try {
        await navigator.clipboard.writeText(text);
      } catch {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        try {
          document.execCommand("copy");
        } catch {}
        document.body.removeChild(ta);
      }
      copyBtn.textContent = "COPIED ✓";
      copyBtn.classList.add("is-copied");
      setTimeout(() => {
        copyBtn.textContent = "COPY";
        copyBtn.classList.remove("is-copied");
      }, 1800);
    });
  }
})();
