import { createServer } from "node:net";

/** İşletim sisteminden boş bir port ister (sabit/rastgele aralık yerine; ana daemon 8770 ve başka dalların testleriyle çakışmaz). */
export function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const srv = createServer();
    srv.once("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address() as { port: number };
      srv.close(() => resolve(port));
    });
  });
}
