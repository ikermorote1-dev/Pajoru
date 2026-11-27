"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";
import { Button, ErrorState, Field, Input, Panel } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/hooks";

export default function Login() {
  const auth = useAuth();
  const [mode, setMode] = useState<"signin" | "register">("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();
  const router = useRouter();
  const registering = mode === "register" && auth.registrationOpen;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (registering) await api.post("/auth/register", { email, password });
      await api.post("/auth/login", { email, password });
      await qc.invalidateQueries();
      router.push("/");
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto mt-10 max-w-md">
      <Panel title={registering ? "Create a researcher account" : "Sign in"} subtitle="Browser session (httpOnly cookie + CSRF token). API clients use API keys instead.">
        <form onSubmit={submit} className="space-y-4">
          <Field label="Email"><Input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <Field label="Password" hint={registering ? "At least 10 characters; stored as a scrypt hash." : undefined}>
            <Input type="password" autoComplete={registering ? "new-password" : "current-password"} required minLength={10} value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
          {error ? <ErrorState error={error} /> : null}
          <Button type="submit" variant="primary" disabled={busy} className="w-full">
            {busy ? (registering ? "Creating account…" : "Signing in…") : registering ? "Create account" : "Sign in"}
          </Button>
          {auth.registrationOpen ? (
            <p className="text-center text-xs text-ink-3">
              {registering ? "Already have an account? " : "No account yet? "}
              <button type="button" className="text-accent hover:underline" onClick={() => { setMode(registering ? "signin" : "register"); setError(null); }}>
                {registering ? "Sign in" : "Create one"}
              </button>
            </p>
          ) : null}
          <p className="text-xs leading-relaxed text-ink-3">
            Demo workspaces print their credentials once when created with <code className="font-mono text-ink-2">nexus demo</code>.
            Public read-only deployments let you browse analytics, replay history and run simulations without an account.
          </p>
        </form>
      </Panel>
    </div>
  );
}
