// frontend/src/components/viewer/GlbViewer.jsx
// An interactive viewer for one GLB: orbit, zoom, a clay toggle, a turntable
// and the model's own animations. It draws only when something changes (a drag,
// a resize, the turntable, a playing move), never in a standing animation loop,
// so an idle page costs the GPU nothing. Import it lazily (React.lazy) so three.js stays out of every
// other page's bundle.

import React, { useEffect, useRef, useState } from "react";
import { Box, CircularProgress, Typography } from "@mui/material";
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

// The turntable's frame cap: smooth enough to read the shape, light on the card.
const TURNTABLE_FPS = 30;
const TURNTABLE_DEG_PER_S = 30;
const CLAY_COLOR = 0xb9b4ac;
// One move blends into the next over this long.
const MOVE_FADE_S = 0.25;

const disposeMaterial = (material) => {
  Object.values(material).forEach((value) => {
    if (value && value.isTexture) value.dispose();
  });
  material.dispose();
};

// While clay is on the meshes hold the clay material; their own materials wait
// in `originals` and are freed here.
const disposeOriginals = (originals) => {
  originals.forEach((material) => {
    (Array.isArray(material) ? material : [material]).filter(Boolean).forEach(disposeMaterial);
  });
  originals.clear();
};

const disposeObject = (root) => {
  root.traverse((node) => {
    if (node.geometry) node.geometry.dispose();
    const materials = Array.isArray(node.material) ? node.material : [node.material];
    materials.filter(Boolean).forEach((material) => {
      if (!material.userData?.shared) disposeMaterial(material);
    });
  });
};

/**
 * @param {string} url        the .glb to show
 * @param {boolean} clay      draw every surface in one matte grey
 * @param {boolean} turntable spin the model about its vertical axis
 * @param {string} move       name of the model's animation to play in a loop; empty holds it still
 * @param {number} viewYaw    camera yaw in degrees (0 = the model's front, +Z);
 *                            a change moves the camera there and undoes any turntable spin
 * @param {number} viewKey    bump to apply viewYaw again when it has not changed
 * @param {number|string} height CSS height of the canvas box
 */
const GlbViewer = ({ url, clay = false, turntable = false, move = "", viewYaw = 0, viewKey = 0, height = 480, background = "#2b2b2b" }) => {
  const mountRef = useRef(null);
  const stateRef = useRef(null);
  const [status, setStatus] = useState("loading");
  const [error, setError] = useState(null);

  // Scene, renderer and controls live as long as the component.
  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return undefined;
    const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.setSize(mount.clientWidth || 1, mount.clientHeight || 1);
    mount.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(background);
    const pmrem = new THREE.PMREMGenerator(renderer);
    const environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = environment;
    const key = new THREE.DirectionalLight(0xffffff, 1.2);
    key.position.set(2, 3, 2.5);
    scene.add(key);

    const camera = new THREE.PerspectiveCamera(35, (mount.clientWidth || 1) / (mount.clientHeight || 1), 0.01, 100);
    camera.position.set(0, 0, 3);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = false;

    const render = () => renderer.render(scene, camera);
    controls.addEventListener("change", render);
    const resize = new ResizeObserver(() => {
      const w = mount.clientWidth || 1;
      const h = mount.clientHeight || 1;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      render();
    });
    resize.observe(mount);

    stateRef.current = { renderer, scene, camera, controls, render, model: null, originals: new Map(), clayMaterial: null, radius: 1, spin: null, mixer: null, clips: [], action: null };
    return () => {
      const state = stateRef.current;
      if (state?.spin) cancelAnimationFrame(state.spin);
      resize.disconnect();
      controls.dispose();
      if (state?.model) disposeObject(state.model);
      if (state) disposeOriginals(state.originals);
      if (state?.clayMaterial) state.clayMaterial.dispose();
      environment.dispose();
      pmrem.dispose();
      renderer.dispose();
      if (renderer.domElement.parentNode === mount) mount.removeChild(renderer.domElement);
      stateRef.current = null;
    };
  }, [background]);

  // Load (or replace) the model and frame it.
  useEffect(() => {
    const state = stateRef.current;
    if (!state || !url) return undefined;
    let cancelled = false;
    setStatus("loading");
    setError(null);
    new GLTFLoader().load(
      url,
      (gltf) => {
        if (cancelled || !stateRef.current) {
          disposeObject(gltf.scene);
          return;
        }
        if (state.model) {
          state.scene.remove(state.model);
          disposeObject(state.model);
        }
        disposeOriginals(state.originals);
        // Centred inside a pivot, so the turntable spins it in place.
        const model = new THREE.Group();
        model.add(gltf.scene);
        const box = new THREE.Box3().setFromObject(gltf.scene);
        const center = box.getCenter(new THREE.Vector3());
        const size = box.getSize(new THREE.Vector3());
        gltf.scene.position.sub(center);
        // A limb leaves the box the figure stands in, so a posed mesh is always drawn.
        gltf.scene.traverse((node) => {
          if (node.isSkinnedMesh) node.frustumCulled = false;
        });
        state.clips = gltf.animations || [];
        state.mixer = state.clips.length ? new THREE.AnimationMixer(gltf.scene) : null;
        state.action = null;
        state.radius = Math.max(size.length() / 2, 0.01);
        state.scene.add(model);
        state.model = model;
        state.controls.target.set(0, 0, 0);
        state.controls.minDistance = state.radius * 0.6;
        state.controls.maxDistance = state.radius * 12;
        setStatus("ready");
      },
      undefined,
      (err) => {
        if (cancelled) return;
        setError(err?.message || String(err));
        setStatus("error");
      },
    );
    return () => {
      cancelled = true;
    };
  }, [url]);

  // Camera to the asked yaw, at a distance that fits the whole model.
  useEffect(() => {
    const state = stateRef.current;
    if (!state || status !== "ready") return;
    const fov = (state.camera.fov * Math.PI) / 180;
    const distance = (state.radius / Math.sin(fov / 2)) * 1.1;
    const yaw = (viewYaw * Math.PI) / 180;
    state.model.rotation.y = 0;
    state.camera.position.set(Math.sin(yaw) * distance, state.radius * 0.15, Math.cos(yaw) * distance);
    state.camera.near = distance / 100;
    state.camera.far = distance * 20;
    state.camera.updateProjectionMatrix();
    state.controls.update();
    state.render();
  }, [viewYaw, viewKey, status]);

  // Clay: one matte material over every mesh; the originals come back after.
  useEffect(() => {
    const state = stateRef.current;
    if (!state?.model || status !== "ready") return;
    if (clay && !state.clayMaterial) {
      state.clayMaterial = new THREE.MeshStandardMaterial({ color: CLAY_COLOR, roughness: 0.85, metalness: 0 });
      state.clayMaterial.userData.shared = true;
    }
    state.model.traverse((node) => {
      if (!node.isMesh) return;
      if (clay) {
        if (!state.originals.has(node)) state.originals.set(node, node.material);
        node.material = state.clayMaterial;
      } else if (state.originals.has(node)) {
        node.material = state.originals.get(node);
      }
    });
    state.render();
  }, [clay, status]);

  // Which move plays; the loop below advances it.
  useEffect(() => {
    const state = stateRef.current;
    if (!state?.mixer || status !== "ready") return;
    const clip = move ? THREE.AnimationClip.findByName(state.clips, move) : null;
    if (!clip) {
      state.mixer.stopAllAction();
      state.action = null;
      state.render();
      return;
    }
    const next = state.mixer.clipAction(clip);
    if (next === state.action) return;
    next.reset().play();
    if (state.action) state.action.crossFadeTo(next, MOVE_FADE_S, false);
    state.action = next;
  }, [move, status]);

  // The only loop: it runs while the turntable is on or a move plays.
  const moving = Boolean(move);
  useEffect(() => {
    const state = stateRef.current;
    if (!state?.model || status !== "ready" || !(turntable || (moving && state.mixer))) return undefined;
    const least = moving ? 0 : 1000 / TURNTABLE_FPS;
    let last = performance.now();
    const step = (now) => {
      const s = stateRef.current;
      if (!s) return;
      const elapsed = Math.max(0, now - last);
      if (elapsed >= least) {
        if (turntable) s.model.rotation.y += ((TURNTABLE_DEG_PER_S * Math.PI) / 180) * (elapsed / 1000);
        // A tab left in the background picks the move up where it was.
        if (moving) s.mixer?.update(Math.min(elapsed / 1000, 0.1));
        last = now;
        s.render();
      }
      s.spin = requestAnimationFrame(step);
    };
    state.spin = requestAnimationFrame(step);
    return () => {
      if (stateRef.current?.spin) cancelAnimationFrame(stateRef.current.spin);
      if (stateRef.current) stateRef.current.spin = null;
    };
  }, [turntable, moving, status]);

  return (
    <Box sx={{ position: "relative", width: "100%", height, borderRadius: 1, overflow: "hidden", bgcolor: background }}>
      <Box ref={mountRef} sx={{ position: "absolute", inset: 0, "& canvas": { display: "block" } }} data-testid="glb-viewer" />
      {status === "loading" && (
        <Box sx={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center" }}>
          <CircularProgress size={32} />
        </Box>
      )}
      {status === "error" && (
        <Box sx={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", p: 2 }}>
          <Typography variant="body2" color="error">{error}</Typography>
        </Box>
      )}
    </Box>
  );
};

export default GlbViewer;
