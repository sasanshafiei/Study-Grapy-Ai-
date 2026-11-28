/** Only the props we use; the full list is in the component. */
export default function DecryptedText(props: {
  text: string;
  animateOn?: "view" | "hover" | "inViewHover" | "click";
  sequential?: boolean;
  speed?: number;
}): React.JSX.Element;
