import Link from "next/link";
import { Navbar } from "@/components/navbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export default function LandingPage() {
  return (
    <div className="min-h-screen flex flex-col">
      <Navbar />
      <main className="flex-1">
        <section className="pt-20 pb-12 px-6">
          <div className="max-w-4xl mx-auto text-center">
            <h1 className="text-4xl md:text-6xl font-bold tracking-tight mb-6">
              Asteria{" "}
              <span className="text-primary">Crypto Futures Terminal</span>
            </h1>
            <p className="text-lg text-muted-foreground mb-10 max-w-2xl mx-auto">
              Terminal riset derivatif kripto, pemantauan whale on-chain, dan
              simulator paper trading perpetual futures dengan disiplin
              manajemen risiko deterministik.
            </p>
            <div className="flex flex-col sm:flex-row gap-4 justify-center">
              <Link href="/register">
                <Button size="lg">Mulai Paper Trading Gratis</Button>
              </Link>
              <Link href="/terminal">
                <Button variant="outline" size="lg">
                  Lihat Terminal
                </Button>
              </Link>
            </div>
          </div>
        </section>

        <section className="py-20 border-t border-input px-6">
          <div className="max-w-6xl mx-auto">
            <div className="text-center mb-12">
              <h2 className="text-2xl font-bold mb-4">Fitur Utama</h2>
              <p className="text-muted-foreground max-w-2xl mx-auto">
                Semua alat yang Anda butuhkan untuk riset derivatif kripto,
                tanpa risiko uang asli.
              </p>
            </div>
            <div className="grid md:grid-cols-3 gap-6">
              <Card>
                <CardHeader>
                  <CardTitle>AI Trading Desk</CardTitle>
                  <CardDescription>
                    Debat dua tahap: Analis Crypto Futures → Bear Skeptic
                    (PROCEED / CAUTION / VETO), lalu RiskGate yang dikodekan
                    keras.
                  </CardDescription>
                </CardHeader>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle>Whale & On-Chain Radar</CardTitle>
                  <CardDescription>
                    Pantau posisi whale, delta notional, dan aliran bursa
                    dari Hyperliquid dan Etherscan V2.
                  </CardDescription>
                </CardHeader>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle>Paper Trading 1-Click</CardTitle>
                  <CardDescription>
                    Simulator isolated margin dengan slippage, fee, dan
                    funding akrual. Tiket konfirmasi 5 menit, drift harga 30
                    bps.
                  </CardDescription>
                </CardHeader>
              </Card>
            </div>
          </div>
        </section>

        <section className="py-20 px-6">
          <div className="max-w-2xl mx-auto text-center">
            <div className="rounded-lg border border-destructive/20 bg-destructive/5 p-8">
              <h3 className="text-xl font-bold text-destructive mb-2">
                Paper Trading Only
              </h3>
              <p className="text-destructive/70 text-sm">
                Asteria adalah alat riset dan simulasi. Tidak ada eksekusi
                uang asli, tidak ada penyimpanan private key exchange, dan
                `LIVE_EXECUTION_HARD_DISABLED` selalu aktif.
              </p>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
