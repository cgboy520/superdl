/** Smooth-scrolls to a form row by element id (the "still missing" links of the order forms). */
export function scrollToSection(id: string): void {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}
