// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title Atlas model registry
/// @notice Stores commitments to model artifacts, never the artifacts.
///         A release key is derived off-chain from the Atlas release id.
///         The transaction sender is the EVM publisher; the Ed25519 manifest
///         signature is committed separately as `signatureHash`.
contract AtlasRegistry {
    struct Release {
        bytes32 modelCommitment;
        bytes32 manifestHash;
        bytes32 artifactRoot;
        bytes32 previous;
        bytes32 signatureHash;
        address publisher;
        uint64 createdAt;
    }

    mapping(bytes32 => Release) private _releases;
    mapping(bytes32 => bool) private _known;

    event Published(
        bytes32 indexed key,
        bytes32 indexed modelCommitment,
        address indexed publisher,
        bytes32 manifestHash,
        bytes32 artifactRoot,
        bytes32 previous,
        bytes32 signatureHash,
        uint64 createdAt
    );

    error AlreadyPublished(bytes32 key);
    error UnknownRelease(bytes32 key);
    error EmptyCommitment();

    /// @notice Publish one model release commitment. First publisher wins.
    function publish(
        bytes32 key,
        bytes32 modelCommitment,
        bytes32 manifestHash,
        bytes32 artifactRoot,
        bytes32 previous,
        bytes32 signatureHash
    ) external returns (Release memory) {
        if (key == bytes32(0) || modelCommitment == bytes32(0) || artifactRoot == bytes32(0)) {
            revert EmptyCommitment();
        }
        if (_known[key]) revert AlreadyPublished(key);
        Release memory entry = Release({
            modelCommitment: modelCommitment,
            manifestHash: manifestHash,
            artifactRoot: artifactRoot,
            previous: previous,
            signatureHash: signatureHash,
            publisher: msg.sender,
            createdAt: uint64(block.timestamp)
        });
        _releases[key] = entry;
        _known[key] = true;
        emit Published(
            key, modelCommitment, msg.sender, manifestHash,
            artifactRoot, previous, signatureHash, entry.createdAt
        );
        return entry;
    }

    function get(bytes32 key) external view returns (Release memory) {
        if (!_known[key]) revert UnknownRelease(key);
        return _releases[key];
    }

    function known(bytes32 key) external view returns (bool) {
        return _known[key];
    }
}
