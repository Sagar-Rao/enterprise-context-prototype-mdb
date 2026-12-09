// mongosh / Compass / VS Code playground: the same queries the Python demo runs, as raw MQL.
//   mongosh "mongodb://localhost:27017/enterprise_context?directConnection=true" queries.mongodb.js
// (or paste blocks one at a time into the mongosh shell)
const T = "piramal";
const OPEN = { validTo: null };
const CASCADE = ["PART_OF","IMPLEMENTS","EXPOSES","TRIGGERED_BY","PUBLISHES","CONSUMES","USES","APPLIES_TO","TARGETS",
                 "VARIANT_OF","HAS_FLAG","CALLS","IN_CLASS","LIFECYCLE","FCU_ROUTE","ALLOCATION_MODEL","MANAGER_REVIEW_ON"];

print("\n1) Impact: what depends on the 'Refer' status, up to 3 hops ($graphLookup + $unwind)");
db.entities.aggregate([
  { $match: { _id: "status:refer" } },
  { $graphLookup: { from: "edges", startWith: "$_id", connectFromField: "impTo", connectToField: "impFrom",
                    as: "path", maxDepth: 2, depthField: "depth",
                    restrictSearchWithMatch: { tenant: T, validTo: null, rel: { $in: CASCADE } } } },
  { $unwind: "$path" },
  { $group: { _id: "$path.impTo", hop: { $min: { $add: ["$path.depth", 1] } }, via: { $first: "$path.key" } } },
  { $sort: { hop: 1, _id: 1 } }
]).forEach(r => print(`  hop ${r.hop}  ${r._id}   <- ${r.via}`));

print("\n2) Conflicts: per (entity, rule), what each source says");
db.edges.aggregate([
  { $match: { tenant: T, ...OPEN, rel: { $in: ["LIFECYCLE","FCU_ROUTE","ALLOCATION_MODEL","MANAGER_REVIEW_ON"] } } },
  { $unwind: "$evidence" },
  { $group: { _id: { src: "$src", rel: "$rel", source: "$evidence.sourceId" }, values: { $addToSet: "$dst" } } },
  { $group: { _id: { src: "$_id.src", rel: "$_id.rel" }, bySource: { $push: { source: "$_id.source", values: "$values" } } } },
  { $match: { "bySource.1": { $exists: true } } }
]).forEach(r => {
  const sets = new Set(r.bySource.map(s => JSON.stringify(s.values.sort())));
  if (sets.size > 1) printjson(r);
});

print("\n3) What changed in the latest ingest run (business rules only)");
const last = db.change_log.find({ tenant: T }).sort({ ts: -1 }).limit(1).toArray()[0];
if (last) db.change_log.find({ tenant: T, runId: last.runId, kind: "CLAIM", fromVersion: { $ne: null } },
                             { _id: 0, change: 1, key: 1, sourceId: 1, remaining: 1 }).forEach(printjson);

print("\n4) Time travel: Gold Loan rules as of 2026-11-01 vs now");
const asOf = ISODate("2026-11-01");
print("  as of 2026-11-01:", db.edges.find({ tenant: T, src: "product:gold-loan", validFrom: { $lte: asOf },
      $or: [{ validTo: null }, { validTo: { $gt: asOf } }] }).map(e => `${e.rel}=${e.dst}`).join(", "));
print("  now:            ", db.edges.find({ tenant: T, src: "product:gold-loan", validTo: null })
      .map(e => `${e.rel}=${e.dst}`).join(", "));

print("\n5) Provenance: why does the graph say UCL needs manager review on Refer?");
db.edges.find({ tenant: T, key: "product:ucl|MANAGER_REVIEW_ON|status:refer" },
              { _id: 0, validFrom: 1, validTo: 1, "evidence.sourceId": 1, "evidence.quote": 1, "retiredEvidence.sourceId": 1,
                "retiredEvidence.retiredAt": 1 }).forEach(printjson);
