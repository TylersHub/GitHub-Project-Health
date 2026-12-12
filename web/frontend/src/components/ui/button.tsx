import { cva, type VariantProps } from "class-variance-authority";
import { forwardRef, type ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 rounded-full font-semibold transition-colors disabled:cursor-progress disabled:opacity-60",
  {
    variants: {
      variant: {
        primary: "bg-ink text-paper hover:bg-ink/85",
        ghost: "text-muted hover:text-ink hover:bg-rule/50",
        link: "text-focus underline underline-offset-4 hover:text-ink rounded-md",
      },
      size: { md: "h-12 px-6 text-[16px]", sm: "h-9 px-3 text-sm", icon: "h-9 w-9" },
    },
    defaultVariants: { variant: "primary", size: "md" },
  },
);

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(({ className, variant, size, ...props }, ref) => (
  <button ref={ref} className={cn(buttonVariants({ variant, size }), className)} {...props} />
));
Button.displayName = "Button";
