import CryptoKit
import Foundation
import LocalAuthentication
import Security

/// The Secure Enclave key can sign only after device-owner authentication.
/// The Keychain stores the sealed key reference and never synchronizes it.
@MainActor
enum CrewOwnerDeviceKey {
    private static let lookup: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "fmvision.crew.owner-signing",
        kSecAttrAccount as String: "p256-v1",
    ]

    enum KeyError: LocalizedError {
        case unavailable
        case keychain(OSStatus)

        var errorDescription: String? {
            switch self {
            case .unavailable: return "Crew grants require a device with a Secure Enclave and an enabled passcode."
            case .keychain(let status): return SecCopyErrorMessageString(status, nil) as String?
                ?? "The Crew owner key could not be read or saved."
            }
        }
    }

    static func publicKey() throws -> String {
        CrewOwnerSignature.publicKey(try load(context: LAContext(), create: true).publicKey)
    }

    static func proof(message: String, revision: String, requestID: UUID) throws -> [String: Any] {
        let context = LAContext()
        context.localizedReason = "Authorize this exact Crew grant."
        let key = try load(context: context, create: false)
        return try CrewOwnerSignature.envelope(
            message: message, revision: revision, requestID: requestID,
            expiresAt: Int(Date().timeIntervalSince1970) + 240, publicKey: key.publicKey
        ) { try key.signature(for: $0) }
    }

    private static func load(
        context: LAContext, create: Bool
    ) throws -> SecureEnclave.P256.Signing.PrivateKey {
        guard SecureEnclave.isAvailable else { throw KeyError.unavailable }
        var query = lookup
        query[kSecReturnData as String] = true
        query[kSecUseDataProtectionKeychain as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecSuccess, let data = result as? Data {
            return try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: data, authenticationContext: context)
        }
        guard create, status == errSecItemNotFound else { throw KeyError.keychain(status) }
        guard let access = SecAccessControlCreateWithFlags(
            nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, [.privateKeyUsage, .userPresence], nil
        ) else { throw KeyError.unavailable }
        let key = try SecureEnclave.P256.Signing.PrivateKey(accessControl: access, authenticationContext: context)
        var record = lookup
        record[kSecAttrAccessible as String] = kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly
        record[kSecValueData as String] = key.dataRepresentation
        record[kSecUseDataProtectionKeychain as String] = true
        let saved = SecItemAdd(record as CFDictionary, nil)
        if saved == errSecDuplicateItem { return try load(context: context, create: false) }
        guard saved == errSecSuccess else { throw KeyError.keychain(saved) }
        return key
    }
}
