"use client";

import { LogOut, ShieldOff } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { api } from "@/lib/api";
import { PRODUCT_NAME } from "@/lib/env";

/** Settings (§A): the account, the data-removal request, and what the product stores. */
export default function SettingsPage() {
  const { me, loading, signOut } = useAuth();
  const router = useRouter();
  const [version, setVersion] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    api<{ version?: string; pipeline_version?: string }>("/version")
      .then((body) => setVersion(body.pipeline_version ?? body.version ?? null))
      .catch(() => setVersion(null));
  }, []);

  if (loading) return <div className="mt-stack h-48 animate-pulse bg-white/[0.03]" />;
  if (!me) {
    return (
      <div className="mt-section">
        <h1 className="display text-display-sm text-ink">Settings</h1>
        <p className="mt-2 text-body-lg text-muted">Sign in to manage your account.</p>
        <Link href="/" className="btn-line mt-5 text-body">Back home</Link>
      </div>
    );
  }

  const redact = async () => {
    setConfirming(false);
    try {
      const body = await api<{ job_id: string | null }>("/me/redact", { method: "POST" });
      setNotice(body.job_id
        ? "Your name and Steam id are hidden now; the stored files are being rewritten."
        : "Your name and Steam id are hidden; there was nothing to rewrite yet.");
    } catch {
      setNotice("The removal request failed. Try again, or contact the operator.");
    }
  };

  return (
    <div className="max-w-2xl">
      <h1 className="display text-display-sm text-ink">Settings</h1>

      <section className="mt-stack border-t border-line pt-4">
        <h2 className="text-body text-ink">Account</h2>
        <dl className="mt-2 grid grid-cols-[120px_minmax(0,1fr)] gap-y-1 text-body">
          <dt className="text-dim">Name</dt>
          <dd className="text-ink">{me.persona_name ?? "–"}</dd>
          <dt className="text-dim">Steam id</dt>
          <dd className="num text-muted">{me.steam_id}</dd>
          <dt className="text-dim">Product</dt>
          <dd className="text-muted" title={version ? `build ${version}` : undefined}>
            {PRODUCT_NAME}
          </dd>
        </dl>
        <div className="mt-4 flex flex-wrap gap-2">
          <Link href={`/players/${me.steam_id}`} className="btn-line text-caption">Open my profile</Link>
          <button type="button" className="btn-line text-caption"
            onClick={async () => {
              await signOut();
              router.push("/");
            }}>
            <LogOut size={13} /> Log out
          </button>
        </div>
      </section>

      <section className="mt-stack-lg border-t border-line pt-4">
        <h2 className="text-body text-ink">Your data</h2>
        <p className="mt-2 text-caption leading-relaxed text-muted">
          A demo you upload is parsed into match tables and a round-by-round replay, stored privately
          in the product file storage. Your name and Steam id appear on the matches you are in;
          other players see the match, not your profile. Removing your data hides your name and id in
          every stored file and deletes your profile; the matches themselves stay for the other players.
        </p>
        {notice ? <p className="mt-2 text-caption text-good">{notice}</p> : null}
        {confirming ? (
          <div className="mt-3 border border-bad/50 p-3">
            <p className="text-caption text-ink">
              Hide your name and Steam id from every stored match and delete your profile?
            </p>
            <div className="mt-2 flex gap-2">
              <button type="button" className="btn-primary !bg-bad !px-3 !py-1.5 text-caption !text-ink"
                onClick={() => void redact()}>
                Yes, remove
              </button>
              <button type="button" className="btn-line !px-3 !py-1.5 text-caption"
                onClick={() => setConfirming(false)}>
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <button type="button" className="btn-line mt-3 text-caption" onClick={() => setConfirming(true)}>
            <ShieldOff size={13} /> Request data removal
          </button>
        )}
      </section>
    </div>
  );
}
