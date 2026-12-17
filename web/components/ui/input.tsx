"use client";

import * as React from "react";

interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  error?: string;
}

const Input = React.forwardRef<HTMLInputElement, InputProps>(
  ({ className, label, error, type, ...props }, ref) => {
    return (
      <div className="space-y-1">
        {label && (
          <label className="block font-mono text-[10px] font-semibold uppercase tracking-wider text-[#8b9bb4]">
            {label}
          </label>
        )}
        <input
          type={type}
          className={[
            "flex h-8 w-full rounded-[2px] border bg-[#06090e] px-2.5 py-1 font-mono text-xs text-[#e6edf3] placeholder:text-[#55647a] focus-visible:outline-none focus-visible:border-amber-500 disabled:cursor-not-allowed disabled:opacity-50",
            error ? "border-red-500" : "border-[#243042]",
            className,
          ]
            .filter(Boolean)
            .join(" ")}
          ref={ref}
          {...props}
        />
        {error && <p className="text-[11px] font-mono text-red-400">{error}</p>}
      </div>
    );
  }
);
Input.displayName = "Input";

export { Input };
