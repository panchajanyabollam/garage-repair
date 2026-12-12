import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "@/components/providers";

export const metadata: Metadata = {
  title: process.env.NEXT_PUBLIC_PRODUCT_NAME ?? "DoorDesk",
  description: "AI front office for garage door companies",
};

// During a deploy the old and new web servers both answer for a few minutes, so a page from one can ask
// the other for a script it doesn't have (ChunkLoadError). Reload once to get a consistent page;
// the timestamp guard stops a reload loop if the asset is really gone.
const RELOAD_ON_STALE_CHUNK = `(function(){
  var KEY="dd-chunk-reload";
  function stale(){
    try{var t=+sessionStorage.getItem(KEY)||0;if(Date.now()-t<30000)return;sessionStorage.setItem(KEY,String(Date.now()));}catch(e){}
    location.reload();
  }
  window.addEventListener("error",function(e){
    var el=e&&e.target;
    if(el&&el.tagName==="SCRIPT"&&String(el.src||"").indexOf("/_next/static/")>-1)stale();
    else if(e&&e.error&&e.error.name==="ChunkLoadError")stale();
  },true);
  window.addEventListener("unhandledrejection",function(e){
    if(e&&e.reason&&e.reason.name==="ChunkLoadError")stale();
  });
})();`;

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <head>
        <script dangerouslySetInnerHTML={{ __html: RELOAD_ON_STALE_CHUNK }} />
      </head>
      <body className="min-h-screen bg-slate-50 text-slate-900 antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
