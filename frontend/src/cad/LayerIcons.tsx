import type { SVGProps } from 'react'

interface IconProps extends SVGProps<SVGSVGElement> {
  size?: number
}

function Base({ size = 14, children, ...rest }: IconProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...rest}
    >
      {children}
    </svg>
  )
}

export function IconEye(props: IconProps) {
  return (
    <Base {...props}>
      <path d="M1.5 8s2.4-4.25 6.5-4.25S14.5 8 14.5 8s-2.4 4.25-6.5 4.25S1.5 8 1.5 8z" />
      <circle cx="8" cy="8" r="2" />
    </Base>
  )
}

export function IconEyeOff(props: IconProps) {
  return (
    <Base {...props}>
      <path d="M2 2l12 12" />
      <path d="M6.4 3.9A6.6 6.6 0 0 1 8 3.75c4.1 0 6.5 4.25 6.5 4.25a11.3 11.3 0 0 1-2.1 2.5" />
      <path d="M9.6 12.1A6.6 6.6 0 0 1 8 12.25C3.9 12.25 1.5 8 1.5 8a11.6 11.6 0 0 1 2.7-3" />
    </Base>
  )
}

export function IconLock(props: IconProps) {
  return (
    <Base {...props}>
      <rect x="3.25" y="7.25" width="9.5" height="6.5" rx="1.2" />
      <path d="M5.25 7.25V5.2a2.75 2.75 0 0 1 5.5 0v2.05" />
    </Base>
  )
}

export function IconUnlock(props: IconProps) {
  return (
    <Base {...props}>
      <rect x="3.25" y="7.25" width="9.5" height="6.5" rx="1.2" />
      <path d="M5.25 7.25V5.2a2.75 2.75 0 0 1 5.15-1.35" />
    </Base>
  )
}

export function IconPrinter(props: IconProps) {
  return (
    <Base {...props}>
      <path d="M4.25 6V2.5h7.5V6" />
      <rect x="2.25" y="6" width="11.5" height="5.25" rx="1" />
      <path d="M4.5 9.75h7v3.75h-7z" />
    </Base>
  )
}

export function IconIsolate(props: IconProps) {
  return (
    <Base {...props}>
      <circle cx="8" cy="8" r="5.5" strokeDasharray="2.5 2" />
      <circle cx="8" cy="8" r="2.2" fill="currentColor" stroke="none" />
    </Base>
  )
}

export function IconFadeArch(props: IconProps) {
  return (
    <Base {...props}>
      <rect x="2" y="2.5" width="12" height="11" rx="1" />
      <path d="M8 2.5v11" />
      <path d="M10.5 5.25h1.5M10.5 8h1.5M10.5 10.75h1.5" opacity={0.5} />
    </Base>
  )
}

export function IconPlus(props: IconProps) {
  return (
    <Base {...props}>
      <path d="M8 3v10M3 8h10" />
    </Base>
  )
}

export function IconTrash(props: IconProps) {
  return (
    <Base {...props}>
      <path d="M3 4.5h10M6 4.5V3h4v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" />
    </Base>
  )
}
