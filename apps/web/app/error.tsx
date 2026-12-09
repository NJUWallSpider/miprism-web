"use client";

import { useEffect } from "react";
import { Button } from "@/components/ui/button";

export default function ErrorPage({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => { if (error.digest) console.error("miprism page error", error.digest); }, [error.digest]);
  return <div className="panel"><h1>Page temporarily unavailable</h1><p>Try loading the page again.</p>
    <Button onClick={reset}>Retry</Button></div>;
}
