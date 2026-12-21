"use client";

import { forwardRef } from "react";
import { cn } from "@/lib/utils";
import { Spinner } from "./Spinner";

type Variant = "primary" | "secondary" | "ghost" | "danger";
type Size = "sm" | "md";
type Shape = "pill" | "rounded";

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  shape?: Shape;
  loading?: boolean;
}

const variantCls: Record<Variant, string> = {
  primary: "bg-white text-black hover:bg-white/80 shadow-sm hover:shadow",
  secondary: "bg-white/[0.06] text-white border border-white/10 hover:bg-white/10",
  ghost: "bg-transparent text-muted hover:bg-white/5 hover:text-ink",
  danger: "bg-transparent text-red-400 border border-red-500/30 hover:bg-red-500/10",
};

const sizeCls: Record<Size, string> = {
  sm: "px-3.5 py-2 text-[13px] gap-1.5",
  md: "px-5 py-2.5 text-sm gap-2",
};

const shapeCls: Record<Shape, string> = {
  pill: "rounded-full",
  rounded: "rounded-lg",
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "primary", size = "md", shape = "pill", loading, disabled, children, ...props }, ref) => (
    <button
      ref={ref}
      disabled={disabled || loading}
      className={cn(
        "inline-flex select-none items-center justify-center font-medium transition-[colors,transform,box-shadow] duration-150 outline-none focus-visible:ring-2 focus-visible:ring-white/30 disabled:pointer-events-none disabled:opacity-50 active:scale-[0.98]",
        variantCls[variant],
        sizeCls[size],
        shapeCls[shape],
        className,
      )}
      {...props}
    >
      {loading && <Spinner className="h-3.5 w-3.5" />}
      {children}
    </button>
  ),
);
Button.displayName = "Button";