// Regenerates profile/icons.json from simple-icons (run: npm i simple-icons && node profile/tools/make_icons.mjs)
import * as si from "simple-icons";
import fs from "node:fs";
const slugs = ["python","pandas","numpy","scikitlearn","tensorflow","pytorch","huggingface","langchain","googlegemini","jupyter","googlecolab",
"databricks","apachespark","apacheairflow","apachekafka","mysql","postgresql","mongodb","sqlite","streamlit","fastapi","flask",
"django","woocommerce","whatsapp","docker","git","github","githubactions","linux","postman","javascript","html5","keras",
"leetcode","codechef","geeksforgeeks","hackerrank","gmail","openjdk","cplusplus"];
const out = {};
const byslug = Object.values(si).filter(v => v && v.slug);
for (const s of slugs) {
  const i = byslug.find(v => v.slug === s);
  if (!i) { console.error("MISSING", s); continue; }
  out[s] = { title: i.title, hex: "#" + i.hex, path: i.path };
}
fs.writeFileSync("profile/icons.json", JSON.stringify(out));
console.log(Object.keys(out).length, "icons");
