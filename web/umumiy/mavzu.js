// mavzu: saqlangan tanlov, bo'lmasa tizim sozlamasi (sahifa miltillamasligi uchun boshida)
(function(){ var t; try{ t = localStorage.getItem("davomat-theme"); }catch(e){}
  if (t !== "light" && t !== "dark") t = matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  document.documentElement.dataset.theme = t; })();
