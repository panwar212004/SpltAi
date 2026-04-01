import "./globals.css";
import AuthProvider from "@/components/AuthProvider";

export const metadata = {
  title: "Split AI - Voice-Driven Website Builder",
  description: "Build websites by speaking. Transform your ideas into real websites using just your voice.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
