// Narrow response types of the investigation API's issuer query (T42). Graph integers reach the client either as
// GraphQL Int (32-bit, a JS number) or as the Neo4j GraphQL BigInt scalar (a decimal string): never as a raw driver
// Integer {low, high} and never as a JS number beyond Number.MAX_SAFE_INTEGER.
export type GraphInt = number | `${bigint}`;

export interface IssuerRef {
  readonly id: string;
  readonly name: string;
}

export interface Claim {
  readonly id: string;
  readonly amount: GraphInt;
  readonly currency: string;
}

export interface Issuer extends IssuerRef {
  readonly parents: readonly IssuerRef[];
  readonly claims: readonly Claim[];
}

export interface IssuerResponse {
  readonly data: { readonly issuer: Issuer | null };
}
