import { Github } from "lucide-react";
import { Panel } from "@/components/common";
import { Button } from "@/components/ui/button";

export function SignIn() {
  return <Panel title="Sign in to miprism">
    <p>Contributors use an invited GitHub account to upload, review receipts and create CLI tokens.</p>
    <div className="toolbar"><Button asChild variant="primary">
      <a href="/api/v1/auth/github"><Github size={15} />Continue with GitHub</a>
    </Button></div>
  </Panel>;
}
