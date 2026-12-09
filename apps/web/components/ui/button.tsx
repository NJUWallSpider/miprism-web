import { Slot } from "@radix-ui/react-slot";
import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

type Props = ComponentProps<"button"> & { asChild?: boolean; variant?: "primary" | "outline" | "active" };
export function Button({ asChild, variant = "outline", className, ...props }: Props) {
  const Element = asChild ? Slot : "button";
  return <Element className={cn("button", "button-" + variant, className)} {...props} />;
}
