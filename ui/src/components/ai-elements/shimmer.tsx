"use client";
/**
 * AI Elements Shimmer, local edit: a CSS keyframe (`amber-shimmer` in globals.css) instead of
 * `motion`, so no component is created during render and reduced motion stops it with every
 * other animation.
 */
import { cn } from "@/lib/utils";
import type { CSSProperties, ElementType } from "react";
import { memo } from "react";

export interface TextShimmerProps {
  children: string;
  as?: ElementType;
  className?: string;
  duration?: number;
  spread?: number;
}

const ShimmerComponent = ({ children, as: Component = "p", className, duration = 2, spread = 2 }: TextShimmerProps) => (
  <Component
    className={cn(
      "shimmer-text relative inline-block bg-[length:250%_100%,auto] bg-clip-text text-transparent",
      "[--bg:linear-gradient(90deg,#0000_calc(50%-var(--spread)),var(--color-background),#0000_calc(50%+var(--spread)))] [background-repeat:no-repeat,padding-box]",
      className,
    )}
    style={
      {
        "--spread": `${(children?.length ?? 0) * spread}px`,
        animationDuration: `${duration}s`,
        backgroundImage: "var(--bg), linear-gradient(var(--color-muted-foreground), var(--color-muted-foreground))",
      } as CSSProperties
    }
  >
    {children}
  </Component>
);

export const Shimmer = memo(ShimmerComponent);
