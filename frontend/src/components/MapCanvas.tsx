import React, { useCallback, useEffect, useRef, useState } from 'react';
import { subscribeArtAssets } from '../assets/artAssets';
import { findProvinceAtPoint, renderParchmentMap } from '../canvas/parchmentRenderer';
import type { BattleRecord, LayerMode, MapGraph, Province } from '../types/map';

interface MapCanvasProps {
  map: MapGraph;
  layer: LayerMode;
  showLabels: boolean;
  showRoutes: boolean;
  selectedProvinceId: string | null;
  selectedNationId: string | null;
  leftInset: number;
  rightInset: number;
  battles?: BattleRecord[];
  focusTarget?: { x: number; y: number; key: number } | null;
  onSelectProvince: (prov: Province | null) => void;
}

export const MapCanvas: React.FC<MapCanvasProps> = ({
  map,
  layer,
  showLabels,
  showRoutes,
  selectedProvinceId,
  selectedNationId,
  leftInset,
  rightInset,
  battles,
  focusTarget,
  onSelectProvince,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const [transform, setTransform] = useState({ x: 0, y: 0, scale: 1 });
  const transformRef = useRef(transform);
  transformRef.current = transform;
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [assetVersion, setAssetVersion] = useState(0);
  const [animPhase, setAnimPhase] = useState(0);
  const focusAnimRef = useRef<number | null>(null);
  const focusPulseRef = useRef<{ x: number; y: number; until: number } | null>(null);
  const draggingRef = useRef<{ active: boolean; moved: boolean; startX: number; startY: number; origX: number; origY: number }>({
    active: false,
    moved: false,
    startX: 0,
    startY: 0,
    origX: 0,
    origY: 0,
  });

  const fitToViewport = useCallback(() => {
    const el = containerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const padLeft = leftInset;
    const padTop = 58;
    const padBottom = 56;
    const padRight = rightInset;
    const availW = Math.max(200, rect.width - padLeft - padRight);
    const availH = Math.max(200, rect.height - padTop - padBottom);
    const scale = Math.min(availW / map.width, availH / map.height) * 0.98;
    const x = padLeft + (availW - map.width * scale) / 2;
    const y = padTop + (availH - map.height * scale) / 2;
    setTransform({ x, y, scale });
  }, [map.width, map.height, leftInset, rightInset]);

  useEffect(() => {
    fitToViewport();
    window.addEventListener('resize', fitToViewport);
    return () => window.removeEventListener('resize', fitToViewport);
  }, [fitToViewport]);

  // Smooth camera pan & zoom toward highlighted event / battle coordinate
  useEffect(() => {
    if (!focusTarget) return;
    const el = containerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;

    if (focusAnimRef.current !== null) {
      window.cancelAnimationFrame(focusAnimRef.current);
      focusAnimRef.current = null;
    }

    const availW = Math.max(200, rect.width - leftInset - rightInset);
    const availH = Math.max(200, rect.height - 58 - 56);
    const centerX = leftInset + availW / 2;
    const centerY = 58 + availH / 2;
    const start = { ...transformRef.current };
    const targetScale = Math.max(1.35, Math.min(1.9, Math.max(start.scale, 1.48)));
    const targetX = centerX - focusTarget.x * targetScale;
    const targetY = centerY - focusTarget.y * targetScale;
    const startTs = performance.now();
    const duration = 460;

    focusPulseRef.current = { x: focusTarget.x, y: focusTarget.y, until: startTs + 3600 };

    const step = (now: number) => {
      const t = Math.min(1, (now - startTs) / duration);
      const ease = 1 - Math.pow(1 - t, 3);
      setTransform({
        x: start.x + (targetX - start.x) * ease,
        y: start.y + (targetY - start.y) * ease,
        scale: start.scale + (targetScale - start.scale) * ease,
      });
      if (t < 1) {
        focusAnimRef.current = window.requestAnimationFrame(step);
      } else {
        focusAnimRef.current = null;
      }
    };
    focusAnimRef.current = window.requestAnimationFrame(step);
    return () => {
      if (focusAnimRef.current !== null) {
        window.cancelAnimationFrame(focusAnimRef.current);
        focusAnimRef.current = null;
      }
    };
  }, [focusTarget, leftInset, rightInset]);

  useEffect(() => {
    const ids = map.nations.map((n) => n.id);
    return subscribeArtAssets(ids, () => {
      setAssetVersion((v) => v + 1);
    });
  }, [map.nations]);

  // Lightweight ~18fps ambient animation loop for marching arrows & wonder golden breath
  useEffect(() => {
    let rafId = 0;
    let lastTs = 0;
    const startTs = performance.now();
    const tick = (now: number) => {
      if (now - lastTs >= 55) {
        lastTs = now;
        setAnimPhase((now - startTs) / 1000);
      }
      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, []);

  // Draw canvas on any state change
  useEffect(() => {
    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return;

    const dpr = window.devicePixelRatio || 1;
    const rect = container.getBoundingClientRect();
    canvas.width = Math.max(1, Math.floor(rect.width * dpr));
    canvas.height = Math.max(1, Math.floor(rect.height * dpr));

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#9fb1ac';
    ctx.fillRect(0, 0, rect.width, rect.height);

    ctx.save();
    ctx.translate(transform.x, transform.y);
    ctx.scale(transform.scale, transform.scale);
    renderParchmentMap(ctx, map, {
      layer,
      showLabels,
      showRoutes,
      selectedProvinceId,
      selectedNationId,
      hoveredProvinceId: hoveredId,
      zoom: transform.scale,
      battles,
      animPhase,
    });

    // Vermilion ink ripple pulse on focused highlight target
    const pulse = focusPulseRef.current;
    if (pulse) {
      const now = performance.now();
      if (now < pulse.until) {
        const phase = ((now % 1100) / 1100);
        const radius = 14 + phase * 44;
        const alpha = (1 - phase) * 0.78;
        ctx.save();
        ctx.strokeStyle = `rgba(176, 46, 36, ${alpha.toFixed(3)})`;
        ctx.lineWidth = 2.6 / Math.max(0.7, transform.scale);
        ctx.beginPath();
        ctx.arc(pulse.x, pulse.y, radius, 0, Math.PI * 2);
        ctx.stroke();
        ctx.strokeStyle = `rgba(218, 165, 68, ${(alpha * 0.7).toFixed(3)})`;
        ctx.lineWidth = 1.4 / Math.max(0.7, transform.scale);
        ctx.beginPath();
        ctx.arc(pulse.x, pulse.y, radius * 0.62, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      } else {
        focusPulseRef.current = null;
      }
    }
    ctx.restore();
  }, [map, layer, showLabels, showRoutes, selectedProvinceId, selectedNationId, hoveredId, transform, battles, assetVersion, animPhase]);

  const clientToMap = (clientX: number, clientY: number) => {
    const rect = containerRef.current!.getBoundingClientRect();
    const mx = (clientX - rect.left - transform.x) / transform.scale;
    const my = (clientY - rect.top - transform.y) / transform.scale;
    return { mx, my };
  };

  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const rect = containerRef.current!.getBoundingClientRect();
    const cx = e.clientX - rect.left;
    const cy = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.14 : 0.88;
    setTransform((prev) => {
      const nextScale = Math.max(0.45, Math.min(3.5, prev.scale * factor));
      const ratio = nextScale / prev.scale;
      return {
        scale: nextScale,
        x: cx - (cx - prev.x) * ratio,
        y: cy - (cy - prev.y) * ratio,
      };
    });
  };

  const handleMouseDown = (e: React.MouseEvent) => {
    draggingRef.current = {
      active: true,
      moved: false,
      startX: e.clientX,
      startY: e.clientY,
      origX: transform.x,
      origY: transform.y,
    };
  };

  const handleMouseMove = (e: React.MouseEvent) => {
    if (draggingRef.current.active) {
      const dx = e.clientX - draggingRef.current.startX;
      const dy = e.clientY - draggingRef.current.startY;
      if (Math.hypot(dx, dy) > 4) draggingRef.current.moved = true;
      setTransform((prev) => ({
        ...prev,
        x: draggingRef.current.origX + dx,
        y: draggingRef.current.origY + dy,
      }));
      return;
    }
    const { mx, my } = clientToMap(e.clientX, e.clientY);
    const hit = findProvinceAtPoint(map, mx, my);
    setHoveredId(hit ? hit.id : null);
  };

  const handleMouseUp = (e: React.MouseEvent) => {
    const wasMoved = draggingRef.current.moved;
    draggingRef.current.active = false;
    if (!wasMoved) {
      const { mx, my } = clientToMap(e.clientX, e.clientY);
      const hit = findProvinceAtPoint(map, mx, my);
      onSelectProvince(hit);
    }
  };

  const adjustZoom = (factor: number) => {
    const rect = containerRef.current?.getBoundingClientRect();
    if (!rect) return;
    const cx = rect.width / 2;
    const cy = rect.height / 2;
    setTransform((prev) => {
      const nextScale = Math.max(0.45, Math.min(3.5, prev.scale * factor));
      const ratio = nextScale / prev.scale;
      return {
        scale: nextScale,
        x: cx - (cx - prev.x) * ratio,
        y: cy - (cy - prev.y) * ratio,
      };
    });
  };

  return (
    <div
      ref={containerRef}
      className="map-stage"
      onWheel={handleWheel}
      onMouseDown={handleMouseDown}
      onMouseMove={handleMouseMove}
      onMouseUp={handleMouseUp}
      onMouseLeave={() => {
        draggingRef.current.active = false;
        setHoveredId(null);
      }}
    >
      <canvas ref={canvasRef} className="map-canvas" />
      <div className="zoom-controls" style={{ right: rightInset > 40 ? rightInset + 8 : 16 }}>
        <button type="button" onClick={() => adjustZoom(1.22)} title="放大">+</button>
        <button type="button" onClick={() => adjustZoom(0.82)} title="缩小">-</button>
        <button type="button" onClick={fitToViewport} title="重置视角">复</button>
      </div>
    </div>
  );
};
