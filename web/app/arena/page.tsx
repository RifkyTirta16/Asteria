import type { Metadata } from "next";
import { ArenaView } from "@/components/arena/arena-view";

export const metadata: Metadata = {
  title: "Strategy Arena | Asteria",
  description:
    "Frozen-manifest multi-profile paper strategy comparison with synchronized equity curves and replay verification.",
};

export default function ArenaPage() {
  return <ArenaView />;
}
