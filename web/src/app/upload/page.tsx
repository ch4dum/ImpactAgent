import type { Metadata } from "next";

import { RecentUploads } from "@/components/recent-uploads";
import { UploadPanel } from "@/components/upload-panel";

export const metadata: Metadata = {
  title: "Upload a demo",
};

export default function UploadPage() {
  return (
    <div className="mx-auto max-w-4xl">
      <UploadPanel />
      <RecentUploads />
    </div>
  );
}
