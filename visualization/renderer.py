"""
renderer.py
-----------
Renders the topology graph as a self-contained HTML file with zero external JS
dependencies (no Plotly). Uses a <canvas> 2D rendering engine with:

  - 3D perspective projection (mouse drag to rotate, scroll to zoom)
  - Depth-sorted painter's algorithm for correct occlusion
  - Radial gradient node spheres with glow halos
  - Quadratic bezier edges with multi-pass glow
  - Pulsating sun corona (RabbitMQ core)
  - Twinkling star field (2000 stars)
  - Cool nebula dust cloud (1000 particles)
  - Planetary ring systems on queue nodes
  - Particle flow animation along all edges
  - Click-to-select with side panel detail view
"""

import json
import math
import random
import networkx as nx

SPACE_BG   = "#02030A"
COOL_BLUE  = "#4A9EFF"
COOL_CYAN  = "#48DBFB"

# ── Colour palette (cool tones) ───────────────────────────────────────────────
COOL_PALETTE = {
    "service":  {"job-submission": "#5B8CFF", "outbox-publisher": "#7AE7FF",
                  "job-worker": "#6C5CE7"},
    "infra":    {"postgres": "#00D2D3", "redis": "#FF6B6B", "minio": "#54A0FF"},
    "obs":      {"prometheus": "#A4B0C8", "grafana": "#747D8C", "jaeger": "#5B8CFF"},
    "exchange": {"jobs.exchange": "#45AAF2", "jobs.retry.exchange": "#48DBFB",
                  "jobs.dlx.exchange": "#00D2D3"},
    "queue":    {"jobs.main.queue": "#0ABDE3", "jobs.retry.queue": "#48DBFB",
                  "jobs.dlq": "#747D8C"},
    "core":     "#4A9EFF",
    "danger":   "#FF6B6B",
}


def _serialize_graph(G: nx.DiGraph, positions: dict) -> dict:
    nodes = []
    for node_id, attrs in G.nodes(data=True):
        n = {"id": node_id}
        for k, v in attrs.items():
            if not k.startswith("_"):
                try:
                    json.dumps(v)
                    n[k] = v
                except (TypeError, OverflowError):
                    n[k] = str(v)
        if node_id in positions:
            n["pos"] = [round(float(p), 4) for p in positions[node_id]]
        nodes.append(n)

    edges = []
    for src, tgt, data in G.edges(data=True):
        e = {"source": src, "target": tgt}
        for k, v in data.items():
            if not k.startswith("_"):
                try:
                    json.dumps(v)
                    e[k] = v
                except (TypeError, OverflowError):
                    e[k] = str(v)
        edges.append(e)

    return {"nodes": nodes, "edges": edges}


# ── JavaScript rendering engine (embedded in HTML) ────────────────────────────

JS_ENGINE = r"""
// ── 3D Math ─────────────────────────────────────────────────────────────────
let rotX = 0.3, rotY = 0.5, zoomFactor = 1.0;
const FOCAL = 150;
let dragStart = null, dragRot = null;
let hoveredNode = null, selectedNode = null;
let particleData = [];

function rotate3d(x, y, z, rx, ry) {
    let crx = Math.cos(rx), srx = Math.sin(rx);
    let cry = Math.cos(ry), sry = Math.sin(ry);
    let x1 = x * cry + z * sry;
    let z1 = -x * sry + z * cry;
    let y1 = y * crx - z1 * srx;
    let z2 = y * srx + z1 * crx;
    return [x1, y1, z2];
}

function project(x, y, z) {
    let [rx, ry, rz] = rotate3d(x, y, z, rotX, rotY);
    let persp = FOCAL / (FOCAL + rz);
    let scale = persp * zoomFactor;
    return {
        sx: W / 2 + rx * scale * 6,
        sy: H / 2 - ry * scale * 6,
        z: rz,
        scale: Math.max(0.01, scale),
    };
}

// ── Bezier helpers ──────────────────────────────────────────────────────────
function edgeMid(x0, y0, z0, x2, y2, z2) {
    return [
        (x0 + x2) / 2 + (z2 - z0) * 0.3,
        (y0 + y2) / 2 + 2,
        (z0 + z2) / 2 + (x0 - x2) * 0.3,
    ];
}

function bezier(t, p0, p1, p2) {
    let u = 1 - t;
    return [
        u*u*p0[0] + 2*u*t*p1[0] + t*t*p2[0],
        u*u*p0[1] + 2*u*t*p1[1] + t*t*p2[1],
        u*u*p0[2] + 2*u*t*p1[2] + t*t*p2[2],
    ];
}

// ── Init particles ──────────────────────────────────────────────────────────
function initParticles(nodes, edges) {
    let byId = {};
    nodes.forEach(n => byId[n.id] = n);
    particleData = [];
    edges.forEach(e => {
        let s = byId[e.source], t = byId[e.target];
        if (!s || !t || !s.pos || !t.pos) return;
        let p0 = s.pos, p2 = t.pos;
        let p1 = edgeMid(p0[0], p0[1], p0[2], p2[0], p2[1], p2[2]);
        let count = 2 + Math.floor(Math.random() * 2);
        for (let i = 0; i < count; i++) {
            particleData.push({
                p0, p1, p2, color: e.color || "#5B8CFF",
                progress: Math.random(),
                speed: 0.003 + Math.random() * 0.008,
            });
        }
    });
}

// ── Stars ───────────────────────────────────────────────────────────────────
let stars = [];
function initStars(count) {
    stars = [];
    for (let i = 0; i < count; i++) {
        let r = 60 + Math.random() * 200;
        let theta = Math.random() * Math.PI * 2;
        let phi = Math.acos(2 * Math.random() - 1);
        stars.push({
            x: r * Math.sin(phi) * Math.cos(theta),
            y: r * Math.cos(phi),
            z: r * Math.sin(phi) * Math.sin(theta),
            size: 0.5 + Math.random() * 2,
            phase: Math.random() * Math.PI * 2,
            speed: 0.3 + Math.random() * 0.7,
        });
    }
}

function drawStars(ctx, time) {
    stars.forEach(s => {
        let p = project(s.x, s.y, s.z);
        if (p.z < -FOCAL * 0.7) return;
        let twinkle = 0.3 + 0.7 * (0.5 + 0.5 * Math.sin(time * s.speed + s.phase));
        let size = s.size * twinkle * p.scale;
        let alpha = twinkle * 0.7;
        ctx.beginPath();
        ctx.arc(p.sx, p.sy, Math.max(0.3, size * 3), 0, Math.PI * 2);
        ctx.fillStyle = `rgba(200, 220, 255, ${alpha})`;
        ctx.fill();
    });
}

// ── Nebula dust ─────────────────────────────────────────────────────────────
let nebulaDust = [];
function initNebula(count) {
    nebulaDust = [];
    for (let i = 0; i < count; i++) {
        let r = 10 + Math.random() * 35;
        let theta = Math.random() * Math.PI * 2;
        let phi = Math.acos(2 * Math.random() - 1);
        let t = r / 35;
        nebulaDust.push({
            x: r * Math.sin(phi) * Math.cos(theta),
            y: r * Math.cos(phi) * 0.5,
            z: r * Math.sin(phi) * Math.sin(theta),
            size: 1 + Math.random() * 3,
            alpha: 0.02 + Math.random() * 0.06,
            r: 0.3 + t * 0.3,
            g: 0.2 + t * 0.2,
            b: 0.9 - t * 0.3,
        });
    }
}

let nebulaAngle = 0;
function drawNebula(ctx, time) {
    nebulaAngle += 0.002;
    ctx.save();
    nebulaDust.forEach(d => {
        let cosA = Math.cos(nebulaAngle), sinA = Math.sin(nebulaAngle);
        let rx = d.x * cosA - d.z * sinA;
        let rz = d.x * sinA + d.z * cosA;
        let p = project(rx, d.y, rz);
        if (p.z < -FOCAL * 0.7) return;
        if (p.scale < 0.05) return;
        let size = d.size * p.scale * 4;
        let alpha = d.alpha * p.scale;
        ctx.beginPath();
        ctx.arc(p.sx, p.sy, Math.max(0.5, size), 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${d.r*255|0},${d.g*255|0},${d.b*255|0},${alpha})`;
        ctx.fill();
    });
    ctx.restore();
}

// ── Orbit rings ─────────────────────────────────────────────────────────────
function drawOrbitRings(ctx, nodes, time) {
    let radii = new Set();
    nodes.forEach(n => {
        if (n.pos) {
            let r = Math.sqrt(n.pos[0]*n.pos[0] + n.pos[2]*n.pos[2]);
            if (r > 5) radii.add(Math.round(r / 5) * 5);
        }
    });
    let sorted = Array.from(radii).sort((a, b) => a - b);
    ctx.save();
    sorted.forEach(r => {
        let pts = [];
        for (let i = 0; i <= 80; i++) {
            let a = (i / 80) * Math.PI * 2;
            let p = project(r * Math.cos(a), 0, r * Math.sin(a));
            if (p.z < -FOCAL * 0.7) { pts.push(null); continue; }
            pts.push(p);
        }
        let pulse = 0.5 + 0.5 * Math.sin(time * 0.5);
        let alpha = (0.05 + 0.05 * pulse) * Math.min(1, zoomFactor * 2);
        ctx.strokeStyle = `rgba(72, 219, 251, ${alpha})`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        let started = false;
        pts.forEach((p, i) => {
            if (!p) { started = false; return; }
            if (!started) { ctx.moveTo(p.sx, p.sy); started = true; }
            else ctx.lineTo(p.sx, p.sy);
        });
        ctx.stroke();
    });
    ctx.restore();
}

// ── Edges ───────────────────────────────────────────────────────────────────
function drawEdge(ctx, srcPos, tgtPos, color, time) {
    let p0 = srcPos, p2 = tgtPos;
    let p1 = edgeMid(p0[0], p0[1], p0[2], p2[0], p2[1], p2[2]);
    let steps = 30;
    let pts = [];
    for (let i = 0; i <= steps; i++) {
        let t = i / steps;
        let b = bezier(t, p0, p1, p2);
        let p = project(b[0], b[1], b[2]);
        if (p.z < -FOCAL * 0.7) { pts.push(null); continue; }
        pts.push(p);
    }
    let pulse = 0.5 + 0.5 * Math.sin(time * 1.5);
    let r = parseInt(color.slice(1,3),16);
    let g = parseInt(color.slice(3,5),16);
    let b = parseInt(color.slice(5,7),16);

    let drawCurve = (width, alpha) => {
        ctx.strokeStyle = `rgba(${r},${g},${b},${alpha})`;
        ctx.lineWidth = width;
        ctx.beginPath();
        let started = false;
        pts.forEach(p => {
            if (!p) { started = false; return; }
            if (!started) { ctx.moveTo(p.sx, p.sy); started = true; }
            else ctx.lineTo(p.sx, p.sy);
        });
        ctx.stroke();
    };

    drawCurve(12, 0.06 + 0.04 * pulse);
    drawCurve(6, 0.15 + 0.1 * pulse);
    drawCurve(2, 0.5 + 0.3 * pulse);
}

// ── Sun corona ──────────────────────────────────────────────────────────────
function drawSun(ctx, x, y, z, time) {
    let p = project(x, y, z);
    if (p.z < -FOCAL * 0.7) return;
    let s = p.scale;
    let pulse1 = 1 + 0.05 * Math.sin(time * 0.8);
    let pulse2 = 1 + 0.08 * Math.sin(time * 0.5 + 1);
    let pulse3 = 1 + 0.1 * Math.sin(time * 0.3 + 2);

    let drawLayer = (radius, alpha, color) => {
        let r = radius * s * 8;
        let grd = ctx.createRadialGradient(p.sx, p.sy, 0, p.sx, p.sy, r);
        grd.addColorStop(0, color);
        grd.addColorStop(0.5, color);
        grd.addColorStop(1, "transparent");
        ctx.beginPath();
        ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
        ctx.fillStyle = grd;
        ctx.fill();
    };

    drawLayer(3.5 * pulse1, 1, "rgba(74, 158, 255, 1)");
    drawLayer(5 * pulse2, 0.25, "rgba(122, 231, 255, 0.25)");
    drawLayer(8 * pulse3, 0.08, "rgba(91, 140, 255, 0.08)");
    drawLayer(12, 0.03, "rgba(74, 158, 255, 0.03)");
}

// ── Rings (queue nodes) ─────────────────────────────────────────────────────
function drawRings(ctx, node, p, time) {
    let r = (node.size || 10) / 10;
    let inner = r * 1.8 * p.scale * 4;
    let outer = r * 3.2 * p.scale * 4;
    if (outer < 2) return;
    ctx.save();
    ctx.translate(p.sx, p.sy);
    let tilt = Math.PI * 0.3;
    ctx.scale(1, Math.cos(tilt));
    let grd = ctx.createRadialGradient(0, 0, inner, 0, 0, outer);
    grd.addColorStop(0, "rgba(72, 219, 251, 0.15)");
    grd.addColorStop(0.5, "rgba(72, 219, 251, 0.3)");
    grd.addColorStop(1, "rgba(72, 219, 251, 0.05)");
    ctx.beginPath();
    ctx.ellipse(0, 0, outer, outer * 0.3, 0, 0, Math.PI * 2);
    ctx.fillStyle = grd;
    ctx.fill();
    ctx.strokeStyle = "rgba(72, 219, 251, 0.2)";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.restore();
}

// ── Nodes ───────────────────────────────────────────────────────────────────
NODE_COLORS = {
    "core": { color: "#4A9EFF", glow: "rgba(74,158,255," },
    "service": { color: "#5B8CFF", glow: "rgba(91,140,255," },
};
let nodeColorMap = {};
__DATA__.nodes.forEach(n => {
    if (n.color) nodeColorMap[n.id] = n.color;
});

function drawNode(ctx, node, p, time) {
    let r = (node.size || 10) / 10 * p.scale * 4;
    if (r < 2) return;
    let isCore = node.type === "core";
    let isDanger = node.danger;
    let color = nodeColorMap[node.id] || "#5B8CFF";
    if (isDanger) color = "#FF6B6B";
    let isHover = hoveredNode && hoveredNode.id === node.id;
    let isSel = selectedNode && selectedNode.id === node.id;
    let glowMul = isHover ? 1.5 : isSel ? 1.3 : 1;

    // Glow halo
    let grd = ctx.createRadialGradient(p.sx, p.sy, 0, p.sx, p.sy, r * 2.5);
    grd.addColorStop(0, color + "40");
    grd.addColorStop(1, "transparent");
    ctx.beginPath();
    ctx.arc(p.sx, p.sy, r * 2.5, 0, Math.PI * 2);
    ctx.fillStyle = grd;
    ctx.fill();

    // Planet sphere
    let sphere = ctx.createRadialGradient(p.sx - r * 0.3, p.sy - r * 0.3, r * 0.1, p.sx, p.sy, r);
    sphere.addColorStop(0, "#ffffff");
    sphere.addColorStop(0.2, color);
    sphere.addColorStop(1, "#000000");
    ctx.beginPath();
    ctx.arc(p.sx, p.sy, r, 0, Math.PI * 2);
    ctx.fillStyle = sphere;
    ctx.fill();

    // Border glow for selected/hovered
    if (isHover || isSel) {
        ctx.strokeStyle = color;
        ctx.lineWidth = isHover ? 2 : 1;
        ctx.globalAlpha = 0.5 + 0.5 * Math.sin(time * 2);
        ctx.stroke();
        ctx.globalAlpha = 1;
    }

    // Rings for queue nodes
    if (node.type === "queue") {
        drawRings(ctx, node, p, time);
    }

    // Label
    let fontSize = Math.max(8, Math.min(14, r * 0.8));
    ctx.font = `${fontSize}px "JetBrains Mono", monospace`;
    ctx.textAlign = "center";
    ctx.fillStyle = "rgba(255,255,255,0.9)";
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = 4;
    ctx.fillText(node.label || node.id, p.sx, p.sy - r - fontSize * 0.5);
    ctx.shadowBlur = 0;
}

// ── Particles ───────────────────────────────────────────────────────────────
function drawParticles(ctx, time, delta) {
    if (!particleData.length) return;
    particleData.forEach(p => {
        p.progress = (p.progress + p.speed * delta) % 1;
        let b = bezier(p.progress, p.p0, p.p1, p.p2);
        let pp = project(b[0], b[1], b[2]);
        if (pp.z < -FOCAL * 0.7) return;
        let size = (2 + Math.sin(p.progress * Math.PI)) * pp.scale * 6;
        let alpha = Math.sin(p.progress * Math.PI) * 0.9;
        ctx.beginPath();
        ctx.arc(pp.sx, pp.sy, Math.max(1, size), 0, Math.PI * 2);
        ctx.fillStyle = p.color;
        ctx.globalAlpha = alpha;
        ctx.fill();
        ctx.globalAlpha = 1;
    });
}

// ── Main render ─────────────────────────────────────────────────────────────
let lastTime = 0;
function render(time) {
    let delta = lastTime ? (time - lastTime) / 16 : 1;
    lastTime = time;

    let canvas = document.getElementById("c");
    let ctx = canvas.getContext("2d");
    canvas.width = canvas.clientWidth * devicePixelRatio;
    canvas.height = canvas.clientHeight * devicePixelRatio;
    ctx.scale(devicePixelRatio, devicePixelRatio);
    W = canvas.clientWidth;
    H = canvas.clientHeight;

    ctx.fillStyle = SPACE_BG;
    ctx.fillRect(0, 0, W, H);

    let byId = {};
    __DATA__.nodes.forEach(n => byId[n.id] = n);

    drawStars(ctx, time / 1000);
    drawNebula(ctx, time / 1000);
    drawOrbitRings(ctx, __DATA__.nodes, time / 1000);

    // Depth sort edges + nodes, draw back to front
    let items = [];
    __DATA__.edges.forEach(e => {
        let s = byId[e.source], t = byId[e.target];
        if (!s || !t || !s.pos || !t.pos) return;
        let p0 = project(s.pos[0], s.pos[1], s.pos[2]);
        let p1 = project(t.pos[0], t.pos[1], t.pos[2]);
        items.push({ type: "edge", src: s.pos, tgt: t.pos, color: e.color || "#5B8CFF",
                     depth: (p0.z + p1.z) / 2 });
    });
    __DATA__.nodes.forEach(n => {
        if (!n.pos) return;
        let p = project(n.pos[0], n.pos[1], n.pos[2]);
        items.push({ type: "node", node: n, p, depth: p.z });
    });
    items.sort((a, b) => a.depth - b.depth);

    items.forEach(item => {
        if (item.type === "edge") {
            drawEdge(ctx, item.src, item.tgt, item.color, time / 1000);
        } else {
            drawNode(ctx, item.node, item.p, time / 1000);
            if (item.node.type === "core") {
                drawSun(ctx, 0, 0, 0, time / 1000);
            }
        }
    });

    drawParticles(ctx, time / 1000, delta);

    // Top-right info
    ctx.fillStyle = "rgba(164, 176, 200, 0.5)";
    ctx.font = '11px "JetBrains Mono", monospace';
    ctx.textAlign = "right";
    let info = __MODE__ === "live" ? "● LIVE" : "⚠ STATIC";
    ctx.fillText(info + "  " + new Date().toLocaleTimeString(), W - 20, 30);

    requestAnimationFrame(render);
}

// ── Interaction ─────────────────────────────────────────────────────────────
function setupInteraction(canvas) {
    let getPos = e => {
        let rect = canvas.getBoundingClientRect();
        return { x: e.clientX - rect.left, y: e.clientY - rect.top };
    };

    canvas.onmousedown = e => {
        dragStart = { x: e.clientX, y: e.clientY };
        dragRot = { x: rotX, y: rotY };
    };
    canvas.onmousemove = e => {
        if (dragStart) {
            let dx = e.clientX - dragStart.x;
            let dy = e.clientY - dragStart.y;
            rotX = dragRot.x + dy * 0.005;
            rotY = dragRot.y + dx * 0.005;
        } else {
            let pos = getPos(e);
            let byId = {};
            __DATA__.nodes.forEach(n => byId[n.id] = n);
            let found = null;
            __DATA__.nodes.forEach(n => {
                if (!n.pos) return;
                let p = project(n.pos[0], n.pos[1], n.pos[2]);
                if (p.z < -FOCAL * 0.7) return;
                let r = (n.size || 10) / 10 * p.scale * 12;
                let dx = pos.x - p.sx, dy = pos.y - p.sy;
                if (dx*dx + dy*dy < r*r) found = n;
            });
            hoveredNode = found;
            canvas.style.cursor = found ? "pointer" : "default";
        }
    };
    canvas.onmouseup = canvas.onmouseleave = () => { dragStart = null; };
    canvas.onwheel = e => {
        e.preventDefault();
        zoomFactor = Math.max(0.15, Math.min(5.0, zoomFactor * (1 - e.deltaY * 0.0012)));
    };
    canvas.onclick = e => {
        let pos = getPos(e);
        let byId = {};
        __DATA__.nodes.forEach(n => byId[n.id] = n);
        let found = null;
        __DATA__.nodes.forEach(n => {
            if (!n.pos) return;
            let p = project(n.pos[0], n.pos[1], n.pos[2]);
            if (p.z < -FOCAL * 0.7) return;
            let r = (n.size || 10) / 10 * p.scale * 12;
            let dx = pos.x - p.sx, dy = pos.y - p.sy;
            if (dx*dx + dy*dy < r*r) found = n;
        });
        selectedNode = found;
        showPanel(found);
    };

    // Touch support (rotation + pinch zoom)
    let touchStart = null, touchPinch = null;
    canvas.ontouchstart = e => {
        if (e.touches.length === 1) {
            let t = e.touches[0];
            touchStart = { x: t.clientX, y: t.clientY, rx: rotX, ry: rotY };
            touchPinch = null;
        } else if (e.touches.length === 2) {
            touchStart = null;
            let t1 = e.touches[0], t2 = e.touches[1];
            touchPinch = {
                dist: Math.hypot(t1.clientX - t2.clientX, t1.clientY - t2.clientY),
                zoom: zoomFactor,
            };
        }
    };
    canvas.ontouchmove = e => {
        e.preventDefault();
        if (touchStart && e.touches.length === 1) {
            let t = e.touches[0];
            rotX = touchStart.rx + (t.clientY - touchStart.y) * 0.005;
            rotY = touchStart.ry + (t.clientX - touchStart.x) * 0.005;
        } else if (touchPinch && e.touches.length === 2) {
            let t1 = e.touches[0], t2 = e.touches[1];
            let dist = Math.hypot(t1.clientX - t2.clientX, t1.clientY - t2.clientY);
            zoomFactor = Math.max(0.15, Math.min(5.0, touchPinch.zoom * (dist / touchPinch.dist)));
        }
    };
    canvas.ontouchend = () => { touchStart = null; touchPinch = null; };
}

// ── Side panel ──────────────────────────────────────────────────────────────
function showPanel(node) {
    let panel = document.getElementById("panel");
    let content = document.getElementById("panel-content");
    if (!node) { panel.classList.remove("open"); return; }
    let html = `<b>${node.label || node.id}</b>`;
    html += `<p style="color:var(--muted);font-size:12px;margin-bottom:12px">${node.id} &bull; ${(node.type||"").toUpperCase()}</p>`;
    if (node.desc) html += `<p style="margin-bottom:12px">${node.desc}</p>`;
    if (node.messages !== undefined) html += stat("Total Messages", node.messages, "var(--primary)");
    if (node.consumers !== undefined) html += stat("Consumers", node.consumers, "#ffffff");
    if (node.rate !== undefined) html += stat("Msg Rate", node.rate + " msg/s", "var(--success)");
    if (node.danger) html += `<div class="alert">${node.danger_reason || "Critical"}</div>`;
    content.innerHTML = html;
    panel.classList.add("open");
}
function closePanel() { document.getElementById("panel").classList.remove("open"); selectedNode = null; }
function stat(label, value, color) {
    return `<div class="stat"><div class="stat-label">${label}</div><div class="stat-value" style="color:${color}">${value}</div></div>`;
}

// ── Init ────────────────────────────────────────────────────────────────────
let W, H;
initStars(2000);
initNebula(1000);
initParticles(__DATA__.nodes, __DATA__.edges);

let canvas = document.getElementById("c");
setupInteraction(canvas);
requestAnimationFrame(render);

// Hide loading screen
setTimeout(() => {
    let ls = document.getElementById("loading");
    if (ls) { ls.style.opacity = "0"; setTimeout(() => ls.style.display = "none", 1000); }
}, 300);
"""

# ── HTML template ────────────────────────────────────────────────────────────

def _generate_html(graph_data: dict, animated: bool,
                   server_mode: bool, mode: str) -> str:
    data_json = json.dumps(graph_data)
    badge_color = "#00cc66" if mode == "live" else "#ffaa00"
    badge_text  = "● LIVE"  if mode == "live" else "⚠ STATIC"

    controls_html = ""
    if server_mode:
        controls_html = f"""
<div id="controls">
  <h1>✦ COSMIC TOPOLOGY</h1>
  <button id="refresh-btn" class="btn" onclick="doRefresh()">⟳ REFRESH</button>
  <label>AUTO <select id="auto-select" onchange="setAutoRefresh()">
    <option value="0">Off</option>
    <option value="10000">10s</option>
    <option value="30000">30s</option>
    <option value="60000">60s</option>
  </select></label>
  <span id="badge" style="color:{badge_color};border-color:{badge_color}">{badge_text}</span>
</div>"""

    refresh_js = ""
    if server_mode:
        refresh_js = """
async function doRefresh() {
    let btn = document.getElementById("refresh-btn");
    btn.textContent = "⏳ SYNCING...";
    try {
        let resp = await fetch("/api/topology");
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        let data = await resp.json();
        let nodes = data.graph.nodes;
        nodes.forEach(n => {
            if (n.pos_hint) n.pos = [n.pos_hint[0] * 50, 0, n.pos_hint[1] * 50];
        });
        // Rebuild particle map
        let byId = {};
        nodes.forEach(n => byId[n.id] = n);
        let edges = data.graph.links || [];
        initParticles(nodes, edges);
        // Update node data
        __DATA__.nodes = nodes;
        __DATA__.edges = edges;
        let badge = document.getElementById("badge");
        if (data.mode === "live") {
            badge.style.color = "#4ADE80"; badge.style.borderColor = "#4ADE80";
            badge.textContent = "● LIVE";
        } else {
            badge.style.color = "#F4C96A"; badge.style.borderColor = "#F4C96A";
            badge.textContent = "⚠ STATIC";
        }
    } catch(e) { showError(e.message); }
    btn.textContent = "⟳ REFRESH";
}
function setAutoRefresh() {
    clearInterval(window._autoTimer);
    let ms = parseInt(document.getElementById("auto-select").value);
    if (ms > 0) window._autoTimer = setInterval(() => {
        if (!document.hidden) doRefresh();
    }, ms);
}
document.addEventListener("visibilitychange", () => {
    if (document.hidden) clearInterval(window._autoTimer);
    else setAutoRefresh();
});
function showError(msg) {
    let t = document.getElementById("toast");
    t.textContent = msg; t.style.display = "block";
    setTimeout(() => t.style.display = "none", 4000);
}"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>✦ Cosmic Topology — Pipeline Galaxy</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;600;700&family=JetBrains+Mono:wght@400;700&display=swap" rel="stylesheet">
  <style>
    :root {{
      --bg: #02030A; --surface: rgba(8,16,31,0.7);
      --primary: #4A9EFF; --secondary: #7AE7FF;
      --highlight: #48DBFB; --success: #00D2D3;
      --danger: #FF6B6B; --text: #ffffff; --muted: #A4B0C8;
    }}
    * {{ margin:0; padding:0; box-sizing:border-box; }}
    body {{ background:var(--bg); color:var(--text); height:100vh; overflow:hidden;
            font-family:'Inter',sans-serif; }}
    canvas {{ display:block; width:100vw; height:100vh; cursor:grab; }}
    canvas:active {{ cursor:grabbing; }}

    #loading {{
      position:fixed; inset:0; background:var(--bg); z-index:9999;
      display:flex; flex-direction:column; align-items:center; justify-content:center;
      transition:opacity 1s ease-out;
    }}
    .loader {{ width:60px; height:60px; border-radius:50%;
              border:2px solid rgba(74,158,255,0.2); border-top-color:var(--primary);
              animation:spin 1s linear infinite; box-shadow:0 0 20px rgba(74,158,255,0.5); }}
    #loading h2 {{ font-family:'Space Grotesk',sans-serif; margin-top:20px;
                  font-weight:400; letter-spacing:3px; color:var(--secondary); }}
    @keyframes spin {{ to {{ transform:rotate(360deg); }} }}

    #controls {{
      position:fixed; top:0; left:0; width:100%; z-index:100;
      display:flex; align-items:center; gap:20px;
      padding:12px 24px; background:var(--surface);
      backdrop-filter:blur(12px); -webkit-backdrop-filter:blur(12px);
      border-bottom:1px solid rgba(255,255,255,0.05);
    }}
    #controls h1 {{ font-family:'Space Grotesk',sans-serif; font-size:16px;
                    font-weight:600; letter-spacing:1px; margin-right:auto; }}
    #badge {{ font-family:'JetBrains Mono',monospace; font-size:11px; font-weight:700;
              padding:4px 12px; border-radius:20px; border:1px solid; }}
    .btn {{
      background:rgba(74,158,255,0.1); border:1px solid rgba(74,158,255,0.4);
      color:var(--secondary); cursor:pointer; padding:6px 16px; border-radius:30px;
      font-size:12px; font-family:'Space Grotesk',sans-serif; font-weight:600;
      transition:all 0.3s;
    }}
    .btn:hover {{ background:rgba(74,158,255,0.25); }}
    select {{ background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.2);
              color:white; padding:4px 8px; border-radius:6px; font-size:11px;
              cursor:pointer; font-family:'JetBrains Mono',monospace; }}

    #panel {{
      position:fixed; top:60px; right:-420px; width:380px; height:calc(100vh - 80px);
      background:var(--surface); backdrop-filter:blur(16px);
      -webkit-backdrop-filter:blur(16px);
      border-left:1px solid rgba(255,255,255,0.1); border-radius:16px 0 0 16px;
      padding:28px; box-shadow:-10px 0 30px rgba(0,0,0,0.5);
      transition:right 0.4s cubic-bezier(0.16,1,0.3,1); z-index:90;
      overflow-y:auto; font-family:'Inter',sans-serif;
    }}
    #panel.open {{ right:0; }}
    #panel .close {{ position:absolute; top:16px; right:16px;
                     background:none; border:none; color:var(--muted);
                     font-size:22px; cursor:pointer; }}
    #panel .close:hover {{ color:var(--text); }}
    #panel-content {{ font-size:14px; line-height:1.6; }}
    #panel-content b {{ color:var(--highlight); font-size:22px; display:block; }}
    .stat {{ background:rgba(255,255,255,0.04); padding:12px; border-radius:10px;
             margin-bottom:8px; border:1px solid rgba(255,255,255,0.05); }}
    .stat-label {{ font-size:11px; color:var(--muted); text-transform:uppercase;
                   letter-spacing:1px; margin-bottom:2px; }}
    .stat-value {{ font-family:'JetBrains Mono',monospace; font-size:28px; font-weight:700; }}
    .alert {{ background:rgba(255,107,107,0.1); border:1px solid rgba(255,107,107,0.4);
              padding:12px; border-radius:10px; margin-top:12px; color:#ff6b6b;
              font-weight:600; }}
    #toast {{
      display:none; position:fixed; bottom:24px; left:50%; transform:translateX(-50%);
      background:rgba(255,107,107,0.15); color:#FF6B6B;
      border:1px solid #FF6B6B; padding:10px 20px; border-radius:30px;
      font-size:12px; z-index:9999; backdrop-filter:blur(8px);
      font-family:'JetBrains Mono',monospace;
    }}

    @media (prefers-reduced-motion) {{
      canvas {{ animation:none !important; }}
    }}
  </style>
</head>
<body>
  <div id="loading">
    <div class="loader"></div>
    <h2>INITIALIZING DEEP SPACE SENSORS</h2>
  </div>

  {controls_html}

  <canvas id="c"></canvas>

  <div id="panel">
    <button class="close" onclick="closePanel()">✕</button>
    <div id="panel-content"><p style="color:var(--muted)">Select a celestial body to view telemetry.</p></div>
  </div>

  <div id="toast"></div>

  <script>
    const SPACE_BG = "{SPACE_BG}";
    const __DATA__ = {data_json};
    const __MODE__ = "{mode}";

    {JS_ENGINE}
    {refresh_js}
  </script>
</body>
</html>"""

    return html


def build_figure_html(G: nx.DiGraph, positions: dict,
                      animated: bool = False,
                      n_particles: int = 30,
                      n_frames: int = 60,
                      n_stars: int = 500,
                      output_path: str = "galaxy.html") -> str:
    graph_data = _serialize_graph(G, positions)
    html = _generate_html(graph_data, animated, server_mode=False, mode="static")
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    return output_path


def build_figure_json(G: nx.DiGraph, positions: dict,
                      animated: bool = False,
                      n_particles: int = 30,
                      n_frames: int = 60,
                      n_stars: int = 500) -> dict:
    return _serialize_graph(G, positions)
