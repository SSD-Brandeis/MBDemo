// Finished RocksDB runs shown under "Experimental RocksDB", by scenario (0 or 1). The page only reads this file.
// { x: labels, xTitle, kops: { buffer: [Kops/s per label] }, total: { buffer: seconds } (optional), look: what to see, setup: one line }
window.RESULTS = {
  1: {
    x: ["P1: inserts", "P2: 10% PQ", "P3: inserts", "P4: 5% RQ", "P5: inserts"], xTitle: "workload phase",
    kops: {
      "Adapt": [105.8, 40.2, 124.4, 14.7, 136.3],
      "InSkip-L": [103.9, 36.9, 116.0, 15.2, 115.9],
      "V-Qscan": [117.8, 26.0, 136.2, 3.9, 131.6],
      "V-Qsort": [108.9, 2.7, 117.6, 3.9, 130.0],
      "Hash-LL": [97.0, 38.5, 113.0, 3.0, 111.8],
      "Hash-V": [97.9, 36.9, 102.1, 2.9, 104.7],
    },
    total: { "Adapt": 292.1, "InSkip-L": 297.2, "V-Qscan": 682.6, "V-Qsort": 1346.3, "Hash-LL": 834.9, "Hash-V": 857.3 },
    look: "Adapt stays close to the fastest buffer in every phase. InSkip-L comes close in total time.",
    setup: "Mean of 3 RocksDB runs with M = 4 MB, E = 128 B, H = 10,000, T = 6, low_pri = 0 and 16M operations.",
  },
};
