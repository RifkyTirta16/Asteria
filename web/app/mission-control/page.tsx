import type { Metadata } from "next";
import { MissionControlView } from "@/components/mission-control/mission-control-view";

export const metadata: Metadata = {
  title: "Mission Control — ASTERIA",
  description:
    "Pemantauan status API, kesiapan database, kesegaran snapshot pasar, portofolio paper, dan status kesiapan bot otonom Asteria.",
};

export default function MissionControlPage() {
  return <MissionControlView />;
}
