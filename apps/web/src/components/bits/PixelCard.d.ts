/** Only the props we use; the full list is in the component. */
export default function PixelCard(props: {
  colors?: string[];
  glowColor?: string;
  className?: string;
  children?: React.ReactNode;
  radius?: number;
  opacity?: number;
  fade?: number;
  gap?: number;
  noFocus?: boolean;
  intro?: boolean;
  introDelay?: number;
}): React.JSX.Element;
