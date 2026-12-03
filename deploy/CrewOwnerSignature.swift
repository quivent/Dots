import CryptoKit
import Foundation

/// Builds an OpenSSH signature envelope for an owner key held by the client.
enum CrewOwnerSignature {
    private static let namespace = Data("fmvision-crew-grant-v1".utf8)
    private static let algorithm = Data("ecdsa-sha2-nistp256".utf8)
    private static let curve = Data("nistp256".utf8)
    private static let hash = Data("sha256".utf8)
    private static let magic = Data("SSHSIG".utf8)

    enum EnvelopeError: Error {
        case invalidCommand
    }

    static func envelope(
        message: String,
        revision: String,
        requestID: UUID,
        expiresAt: Int,
        publicKey: P256.Signing.PublicKey,
        using signer: (Data) throws -> P256.Signing.ECDSASignature
    ) throws -> [String: Any] {
        guard !message.isEmpty, message.utf8.count <= 512,
              message.utf8.allSatisfy({ (32...126).contains($0) }),
              revision.utf8.count == 64,
              revision.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) })
        else { throw EnvelopeError.invalidCommand }
        var fields: [String: Any] = [
            "message": message, "revision": revision,
            "requestId": requestID.uuidString.lowercased(), "expiresAt": expiresAt,
        ]
        let payload = try JSONSerialization.data(withJSONObject: fields, options: [.sortedKeys, .withoutEscapingSlashes])
        fields["signature"] = try sign(payload: payload, publicKey: publicKey, using: signer)
        return fields
    }

    static func publicKey(_ key: P256.Signing.PublicKey) -> String {
        "ecdsa-sha2-nistp256 " + publicBlob(key).base64EncodedString()
    }

    static func sign(
        payload: Data,
        publicKey: P256.Signing.PublicKey,
        using signer: (Data) throws -> P256.Signing.ECDSASignature
    ) rethrows -> String {
        let attributes = field(namespace) + field(Data()) + field(hash)
        let message = magic + attributes + field(Data(SHA256.hash(data: payload)))
        let raw = try signer(message).rawRepresentation
        let scalars = field(mpint(raw.prefix(32))) + field(mpint(raw.suffix(32)))
        let signature = field(algorithm) + field(scalars)
        let envelope = magic + Data([0, 0, 0, 1]) + field(publicBlob(publicKey))
            + attributes + field(signature)
        let encoded = envelope.base64EncodedString(options: [.lineLength64Characters, .endLineWithLineFeed])
        return "-----BEGIN SSH SIGNATURE-----\n" + encoded + "\n-----END SSH SIGNATURE-----\n"
    }

    private static func publicBlob(_ key: P256.Signing.PublicKey) -> Data {
        field(algorithm) + field(curve) + field(key.x963Representation)
    }

    private static func field(_ value: Data) -> Data {
        var length = UInt32(value.count).bigEndian
        return withUnsafeBytes(of: &length) { Data($0) } + value
    }

    private static func mpint(_ bytes: Data.SubSequence) -> Data {
        let magnitude = Data(bytes.drop(while: { $0 == 0 }))
        guard let first = magnitude.first, first >= 128 else { return magnitude }
        return Data([0]) + magnitude
    }
}
