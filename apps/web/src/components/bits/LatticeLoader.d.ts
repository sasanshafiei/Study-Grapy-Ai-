/** Only the props we use; the full list is in the component. */
export default function LatticeLoader(props: {
  status?: "working" | "done" | "error";
  label?: string;
  pattern?: string;
  cellSize?: number;
  fontSize?: number;
}): React.JSX.Element;
