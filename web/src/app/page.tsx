import { Features, HowItWorks, SiteFooter } from "@/components/home-sections";
import { Hero } from "@/components/hero";
import { RecentUploads } from "@/components/recent-uploads";
import { UploadPanel } from "@/components/upload-panel";

export default function HomePage() {
  return (
    <div className="space-y-24">
      <Hero />
      <UploadPanel />
      <RecentUploads />
      <Features />
      <HowItWorks />
      <SiteFooter />
    </div>
  );
}
