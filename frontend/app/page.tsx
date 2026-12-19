import { ResearchWorkspace } from "./research-workspace";
import { pdfLimit } from "./pdf-limit";

export default function Home() {
  return <ResearchWorkspace pdfLimit={pdfLimit} />;
}
