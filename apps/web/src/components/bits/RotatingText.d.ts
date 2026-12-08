/** Only the props we use; the full list is in the component. */
export default function RotatingText(props: {
  texts: string[];
  mainClassName?: string;
  highlight?: boolean;
  highlightColor?: string;
  auto?: boolean;
  pauseOnHover?: boolean;
  staggerDuration?: number;
  rotationInterval?: number;
}): React.JSX.Element;
