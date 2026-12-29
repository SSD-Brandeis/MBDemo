# BufferBench: Interactive Demo

An interactive demo of *[Mind the Buffer: Dissecting the LSM-Buffer Design Space](https://www.vldb.org/pvldb/vol20/p784-chen.pdf)*
(PVLDB 2026).

**Live demo:** https://ssd-brandeis.github.io/MBDemo/

## Two ways to run

| Mode         | What runs                                 | Where                         | Requirements                 |
|--------------|-------------------------------------------|-------------------------------|------------------------------|
| Simulator    | A model of the buffers and the LSM-tree   | In the browser                | None                         |
| Real RocksDB | RocksDB with the paper's buffers          | On your machine, local server | Python 3.9+, C++ toolchain   |

## Quick start

### Simulator

Open the [live demo](https://ssd-brandeis.github.io/MBDemo/), or open `demo/static/index.html` locally.

### Real RocksDB

1. Clone the repository.
   ```sh
   git clone https://github.com/SSD-Brandeis/MBDemo.git
   cd MBDemo
   ```
2. Build the engine. This clones [LSMMemoryProfiling](https://github.com/SSD-Brandeis/LSMMemoryProfiling) next to this repository and compiles it.
   ```sh
   bash setup.sh
   ```
3. Start the local server, then open http://127.0.0.1:8090.
   ```sh
   python3 demo/server.py
   ```
4. In step 3 (**Evaluation and Playback**), set **Results from** to **Experimental RocksDB** and run the workload.

## Citation

```bibtex
@article{chen2026mind,
  author  = {Chen, Boao and Kaushik, Shubham and Sarkar, Subhadeep},
  title   = {{Mind the Buffer: Dissecting the LSM-Buffer Design Space}},
  journal = {Proceedings of the VLDB Endowment},
  volume  = {20},
  number  = {3},
  pages   = {784--797},
  year    = {2026},
  doi     = {10.14778/3860016.3860040}
}
```
