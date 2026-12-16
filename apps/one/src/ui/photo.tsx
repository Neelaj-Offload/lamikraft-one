"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { cx } from "@/lib/cx";

/** The small rendition of a stored file (`?variant=thumb|medium`); other sources are used as they are. */
export function variantOf(src: string, variant: "thumb" | "medium"): string {
  if (!src.startsWith("/api/v1/files/")) return src;
  return `${src}${src.includes("?") ? "&" : "?"}variant=${variant}`;
}

export interface PhotoProps {
  /** Sources tried in order: a small rendition first, then the original. Empty or all failing shows `fallback`. */
  sources: readonly (string | null | undefined)[];
  alt?: string;
  /** `contain` for product photos on a plain ground, `cover` for decor swatches. */
  fit?: "contain" | "cover";
  width?: number;
  height?: number;
  className?: string;
  /** Shown when there is no source or every source failed. */
  fallback?: ReactNode;
}

/**
 * A photo that loads like it belongs here: the frame holds its space with the skeleton shimmer, the image
 * resolves from a light blur when it arrives, and a missing small rendition falls back to the original once
 * before the fallback shows. Lazy and async-decoded; the shimmer stops under reduced motion.
 */
export function Photo({ sources, alt = "", fit = "contain", width, height, className, fallback = null }: PhotoProps) {
  const list = sources.filter((s): s is string => Boolean(s));
  const key = list.join("|");
  const [state, setState] = useState<{ key: string; index: number; ready: boolean }>({ key, index: 0, ready: false });
  const current = state.key === key ? state : { key, index: 0, ready: false };
  const ref = useRef<HTMLImageElement | null>(null);

  const markReady = useCallback(() => setState((s) => (s.key === key ? { ...s, ready: true } : { key, index: 0, ready: true })), [key]);
  const next = useCallback(
    () => setState((s) => {
      const base = s.key === key ? s : { key, index: 0, ready: false };
      return { ...base, index: base.index + 1, ready: false };
    }),
    [key],
  );

  // An image the browser already holds can finish before React attaches onLoad.
  useEffect(() => {
    const img = ref.current;
    if (img && img.complete && img.naturalWidth > 0 && !current.ready) markReady();
  }, [current.index, current.ready, key, markReady]);

  const src = list[current.index];
  if (!src) return <>{fallback}</>;
  return (
    <span className={cx("lk-photo", className)} data-state={current.ready ? "ready" : "loading"} data-fit={fit}>
      {/* Product photos come from the API and swatches are build assets; neither needs the image optimiser. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        ref={ref}
        key={src}
        src={src}
        alt={alt}
        width={width}
        height={height}
        loading="lazy"
        decoding="async"
        onLoad={markReady}
        onError={next}
      />
    </span>
  );
}
