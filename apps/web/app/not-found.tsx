import Link from "next/link";
import { Heading } from "@/components/common";

export default function Missing() {
  return <><Heading title="Record unavailable">Published runs and experiments are listed in Benchmarks.</Heading>
    <Link href="/benchmarks">Back to benchmarks</Link></>;
}
