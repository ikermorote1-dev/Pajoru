"use client";

import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { SERIES } from "./index";
import { type Mat3, principalRotation, rotate } from "./orient";

export interface TwinNode { id: number; label: string; x: number; y: number; z: number; cluster: number; vol: number; return: number; degree: number; centrality: number }
export interface TwinEdge { source: number; target: number; rho: number; mst: boolean }

/**
 * 3-D correlation network. Nodes are one InstancedMesh (one draw call), edges one LineSegments.
 * Node colour = cluster (categorical slots in fixed order); edge colour = sign of correlation;
 * MST edges are brighter. Positions animate between frames (they are Procrustes-aligned server-side).
 */
export function Network3D({ nodes, edges, highlight, showAllEdges, height = 520 }: {
  nodes: TwinNode[]; edges: TwinEdge[]; highlight?: string; showAllEdges: boolean; height?: number;
}) {
  const mount = useRef<HTMLDivElement | null>(null);
  const labels = useRef<HTMLDivElement | null>(null);
  const state = useRef<{
    renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera; controls: OrbitControls;
    mesh: THREE.InstancedMesh | null; lines: THREE.LineSegments | null; current: THREE.Vector3[]; target: THREE.Vector3[];
    raf: number; t0: number;
  } | null>(null);
  const [hover, setHover] = useState<{ node: TwinNode; x: number; y: number } | null>(null);
  // Viewpoint: one rotation per node set, reused across timeline frames so the animation stays coherent.
  const orientation = useRef<{ ids: string; r: Mat3 } | null>(null);

  // one-time scene setup
  useEffect(() => {
    const el = mount.current;
    if (!el) return;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(el.clientWidth, height);
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    scene.fog = new THREE.FogExp2(0x060b16, 0.12);
    const camera = new THREE.PerspectiveCamera(50, el.clientWidth / height, 0.01, 100);
    camera.position.set(0, 0, 3.2);
    scene.add(new THREE.AmbientLight(0xffffff, 0.7));
    const dir = new THREE.DirectionalLight(0xffffff, 0.8);
    dir.position.set(2, 3, 4);
    scene.add(dir);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.autoRotate = true;
    controls.autoRotateSpeed = 0.35;
    state.current = { renderer, scene, camera, controls, mesh: null, lines: null, current: [], target: [], raf: 0, t0: 0 };
    const onResize = () => {
      const w = el.clientWidth;
      renderer.setSize(w, height);
      camera.aspect = w / height;
      camera.updateProjectionMatrix();
    };
    const ro = new ResizeObserver(onResize);
    ro.observe(el);
    const loop = () => {
      const st = state.current;
      if (!st) return;
      st.raf = requestAnimationFrame(loop);
      st.controls.update();
      // ease node positions towards the target frame
      if (st.mesh && st.current.length === st.target.length) {
        const k = Math.min(1, (performance.now() - st.t0) / 450);
        const m = new THREE.Matrix4();
        const pos = st.lines?.geometry.getAttribute("position") as THREE.BufferAttribute | undefined;
        st.current.forEach((p, i) => {
          const q = p.clone().lerp(st.target[i], k);
          const s = (st.mesh!.userData.scales as number[])[i] ?? 1;
          m.makeScale(s, s, s).setPosition(q);
          st.mesh!.setMatrixAt(i, m);
          (st.mesh!.userData.live as THREE.Vector3[])[i] = q;
        });
        st.mesh.instanceMatrix.needsUpdate = true;
        if (pos && st.lines) {
          const pairs = st.lines.userData.pairs as Array<[number, number]>;
          const live = st.mesh.userData.live as THREE.Vector3[];
          pairs.forEach(([a, b], j) => {
            pos.setXYZ(2 * j, live[a].x, live[a].y, live[a].z);
            pos.setXYZ(2 * j + 1, live[b].x, live[b].y, live[b].z);
          });
          pos.needsUpdate = true;
        }
        if (k >= 1) st.current = st.target.map((v) => v.clone());
      }
      st.renderer.render(st.scene, st.camera);
      // HTML labels
      const lab = labels.current;
      if (lab && st.mesh) {
        const live = st.mesh.userData.live as THREE.Vector3[];
        const w = el.clientWidth;
        Array.from(lab.children).forEach((child, i) => {
          const v = live[i]?.clone().project(st.camera);
          if (!v) return;
          (child as HTMLElement).style.transform = `translate(${((v.x + 1) / 2) * w}px, ${((1 - v.y) / 2) * height}px)`;
          (child as HTMLElement).style.opacity = v.z < 1 ? "1" : "0";
        });
      }
    };
    loop();
    return () => {
      ro.disconnect();
      cancelAnimationFrame(state.current?.raf ?? 0);
      controls.dispose();
      renderer.dispose();
      el.removeChild(renderer.domElement);
      state.current = null;
    };
  }, [height]);

  // (re)build geometry when the node set or edges change
  useEffect(() => {
    const st = state.current;
    if (!st) return;
    // Centre, rotate the principal axes into the screen plane (rigid: distances unchanged) and scale
    // uniformly. The API layout is already SMACOF-refined, so no distortion is applied.
    const m = nodes.length || 1;
    const [cx, cy, cz] = (["x", "y", "z"] as const).map((k) => nodes.reduce((a, n) => a + n[k], 0) / m);
    const centred = nodes.map((n) => [n.x - cx, n.y - cy, n.z - cz] as [number, number, number]);
    const ids = nodes.map((n) => n.id).join();
    if (orientation.current?.ids !== ids) orientation.current = { ids, r: principalRotation(centred) };
    const rotated = centred.map((p) => rotate(orientation.current!.r, p));
    const rmax = Math.max(1e-9, ...rotated.map((p) => Math.hypot(p[0], p[1], p[2])));
    const k = 1.1 / rmax;
    const target = rotated.map((p) => new THREE.Vector3(p[0] * k, p[1] * k, p[2] * k));
    const sameSet = st.mesh && (st.mesh.userData.ids as number[]).join() === nodes.map((n) => n.id).join();
    if (!sameSet) {
      if (st.mesh) { st.scene.remove(st.mesh); st.mesh.geometry.dispose(); }
      const geo = new THREE.SphereGeometry(0.045, 20, 14);
      const mat = new THREE.MeshStandardMaterial({ roughness: 0.4, metalness: 0.1 });
      const mesh = new THREE.InstancedMesh(geo, mat, nodes.length);
      mesh.userData = { ids: nodes.map((n) => n.id), live: target.map((v) => v.clone()), scales: [] };
      st.scene.add(mesh);
      st.mesh = mesh;
      st.current = target.map((v) => v.clone());
    }
    const mesh = st.mesh!;
    const q = (highlight ?? "").trim().toUpperCase();
    const color = new THREE.Color();
    mesh.userData.scales = nodes.map((n) => 0.7 + 1.1 * n.centrality + (q && n.label.toUpperCase().includes(q) ? 0.8 : 0));
    nodes.forEach((n, i) => {
      color.set(SERIES[(n.cluster - 1) % 8]);
      if (q && !n.label.toUpperCase().includes(q)) color.multiplyScalar(0.35);
      mesh.setColorAt(i, color);
    });
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    // edges
    if (st.lines) { st.scene.remove(st.lines); st.lines.geometry.dispose(); }
    const shown = edges.filter((e) => e.mst || showAllEdges);
    const positions = new Float32Array(shown.length * 6);
    const colors = new Float32Array(shown.length * 6);
    const c = new THREE.Color();
    shown.forEach((e, j) => {
      c.set(e.rho >= 0 ? "#338ced" : "#eb6263");
      const intensity = e.mst ? 1.0 : 0.25 + 0.5 * Math.abs(e.rho);
      for (const k of [0, 1]) {
        colors[6 * j + 3 * k] = c.r * intensity;
        colors[6 * j + 3 * k + 1] = c.g * intensity;
        colors[6 * j + 3 * k + 2] = c.b * intensity;
      }
    });
    const lgeo = new THREE.BufferGeometry();
    lgeo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    lgeo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    const lines = new THREE.LineSegments(lgeo, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.9 }));
    lines.userData = { pairs: shown.map((e) => [e.source, e.target]) };
    st.scene.add(lines);
    st.lines = lines;
    st.target = target;
    st.t0 = performance.now();
  }, [nodes, edges, highlight, showAllEdges]);

  const onMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const st = state.current;
    if (!st?.mesh || !mount.current) return;
    const rect = mount.current.getBoundingClientRect();
    const pointer = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(pointer, st.camera);
    const hit = ray.intersectObject(st.mesh)[0];
    if (hit?.instanceId !== undefined && nodes[hit.instanceId]) {
      setHover({ node: nodes[hit.instanceId], x: e.clientX - rect.left, y: e.clientY - rect.top });
      st.controls.autoRotate = false;
    } else {
      setHover(null);
    }
  };

  return (
    <div className="relative w-full overflow-hidden rounded-md border border-line bg-[radial-gradient(ellipse_at_center,#0d1a2e_0%,#060b16_75%)]" style={{ height }}
      onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
      <div ref={mount} className="absolute inset-0" aria-label="3-D correlation network" role="img" />
      <div ref={labels} className="pointer-events-none absolute inset-0">
        {nodes.map((n) => (
          <span key={n.id} className="absolute -translate-x-1/2 translate-y-2 font-mono text-[10px] whitespace-nowrap text-ink-2" style={{ left: 0, top: 0 }}>{n.label}</span>
        ))}
      </div>
      {hover ? (
        <div className="pointer-events-none absolute z-10 rounded-md border border-line-strong bg-[#0a1220]/95 px-2.5 py-1.5 text-[11px]" style={{ left: hover.x + 12, top: hover.y + 12 }}>
          <p className="font-semibold text-ink">{hover.node.label}</p>
          <p className="text-ink-2">cluster {hover.node.cluster} · degree {hover.node.degree}</p>
          <p className="num text-ink-2">vol {(hover.node.vol * 100).toFixed(1)}% · return {(hover.node.return * 100).toFixed(1)}%</p>
          <p className="num text-ink-3">centrality {hover.node.centrality.toFixed(2)}</p>
        </div>
      ) : null}
    </div>
  );
}
