"use client";

import * as React from "react";

type ButtonVariant = "default" | "destructive" | "outline" | "secondary" | "ghost" | "link";
type ButtonSize = "default" | "sm" | "lg" | "icon";

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

const variantClasses: Record<ButtonVariant, string> = {
  default: "bg-amber-500 text-[#090b0f] font-semibold hover:bg-amber-400 border border-amber-400/50",
  destructive: "bg-red-600 text-white font-semibold hover:bg-red-500 border border-red-500/60",
  outline: "border border-[#2b3648] bg-[#0f141c] text-[#d8e1ec] hover:bg-[#1a2230] hover:border-amber-500/60",
  secondary: "bg-[#151c27] text-[#d8e1ec] border border-[#243042] hover:bg-[#1d2636]",
  ghost: "text-[#9fb0c7] hover:bg-[#151c27] hover:text-[#e6edf3]",
  link: "text-amber-400 underline-offset-4 hover:underline",
};

const sizeClasses: Record<ButtonSize, string> = {
  default: "h-8 px-3 py-1.5 text-xs",
  sm: "h-7 px-2.5 text-[11px]",
  lg: "h-9 px-5 text-xs",
  icon: "h-8 w-8",
};

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "default", size = "default", ...props }, ref) => {
    return (
      <button
        className={[
          "inline-flex items-center justify-center whitespace-nowrap rounded-[2px] font-mono uppercase tracking-wider transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500 disabled:pointer-events-none disabled:opacity-45",
          variantClasses[variant],
          sizeClasses[size],
          className,
        ]
          .filter(Boolean)
          .join(" ")}
        ref={ref}
        {...props}
      />
    );
  }
);
Button.displayName = "Button";

export { Button };
