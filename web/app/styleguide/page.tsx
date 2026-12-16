import { notFound } from "next/navigation";
import { Gallery } from "./Gallery";

// Development only (design.md §9, step D0).
export default function Styleguide() {
  if (process.env.NODE_ENV === "production") notFound();
  return <Gallery />;
}
