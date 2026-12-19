// Pass the server's limit to the browser so it can reject oversized files before upload.
export const pdfLimit = process.env.VERCEL
  ? { bytes: 4_500_000, label: "4.5 MB" }
  : { bytes: 20 * 1024 * 1024, label: "20 MB" };
