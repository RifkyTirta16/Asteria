"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Button } from "./ui/button";

const NAV_LINKS = [
  { href: "/", label: "Beranda" },
  { href: "/login", label: "Masuk" },
  { href: "/register", label: "Daftar" },
  { href: "/terminal", label: "Terminal" },
];

export function Navbar() {
  const pathname = usePathname();
  return (
    <nav className="sticky top-0 z-50 border-b border-input bg-background/80 backdrop-blur-lg">
      <div className="flex items-center justify-between px-6 py-4">
        <Link href="/" className="flex items-center gap-2">
          <span className="rounded-md bg-primary px-2 py-1 text-xs font-bold text-primary-foreground">
            A
          </span>
          <span className="font-bold tracking-tight">Asteria</span>
        </Link>
        <div className="hidden md:flex items-center gap-6">
          {NAV_LINKS.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              className={`text-sm font-medium transition-colors ${
                pathname === link.href ? "text-primary" : "text-muted-foreground hover:text-primary"
              }`}
            >
              {link.label}
            </Link>
          ))}
        </div>
        <div className="flex items-center gap-3">
          <span className="hidden md:flex items-center gap-2 text-xs">
            <span className="w-2 h-2 rounded-full bg-green-500"></span>
            <span className="text-muted-foreground">Paper Trading Only</span>
          </span>
          <Button variant="outline" size="sm">
            Masuk
          </Button>
        </div>
      </div>
    </nav>
  );
}
