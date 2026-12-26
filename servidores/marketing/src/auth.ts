// JWT HS256 del contrato del grupo: validación de entrada y token de servicio hacia Base de datos.
import { jwtVerify, SignJWT } from "jose";

export const ROLES = ["cliente", "farmaceutico", "gerente"] as const;
export type Rol = (typeof ROLES)[number];

export async function verificarToken(token: string, secreto: Uint8Array): Promise<Rol> {
  const { payload } = await jwtVerify(token, secreto, {
    algorithms: ["HS256"],
    requiredClaims: ["exp", "sub"],
    clockTolerance: 5,
  });
  const rol = payload.rol as Rol;
  if (!payload.sub || !ROLES.includes(rol)) throw new Error("rol no permitido");
  return rol;
}

export function tokenServicio(secreto: Uint8Array): Promise<string> {
  return new SignJWT({ rol: "gerente" })
    .setProtectedHeader({ alg: "HS256" })
    .setSubject("servicio-marketing")
    .setIssuedAt()
    .setExpirationTime("5m")
    .sign(secreto);
}
