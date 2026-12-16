// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {AtlasRegistry} from "../src/AtlasRegistry.sol";

contract AtlasRegistryTest is Test {
    AtlasRegistry private registry;
    bytes32 private constant KEY = keccak256("atl-demo");
    bytes32 private constant MODEL = keccak256("model");
    bytes32 private constant MANIFEST = keccak256("manifest");
    bytes32 private constant ROOT = keccak256("root");
    bytes32 private constant SIG = keccak256("signature");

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

    function setUp() public {
        registry = new AtlasRegistry();
    }

    function testPublishAndRead() public {
        vm.expectEmit(true, true, true, true, address(registry));
        emit Published(KEY, MODEL, address(this), MANIFEST, ROOT, bytes32(0), SIG, uint64(block.timestamp));
        AtlasRegistry.Release memory entry =
            registry.publish(KEY, MODEL, MANIFEST, ROOT, bytes32(0), SIG);

        assertEq(entry.modelCommitment, MODEL);
        assertEq(entry.manifestHash, MANIFEST);
        assertEq(entry.artifactRoot, ROOT);
        assertEq(entry.publisher, address(this));
        assertEq(entry.signatureHash, SIG);
        assertTrue(registry.known(KEY));

        AtlasRegistry.Release memory stored = registry.get(KEY);
        assertEq(stored.artifactRoot, ROOT);
        assertEq(stored.publisher, address(this));
    }

    function testDuplicateIsRejected() public {
        registry.publish(KEY, MODEL, MANIFEST, ROOT, bytes32(0), SIG);
        vm.expectRevert(abi.encodeWithSelector(AtlasRegistry.AlreadyPublished.selector, KEY));
        registry.publish(KEY, MODEL, MANIFEST, ROOT, bytes32(0), SIG);
    }

    function testUnknownReleaseReverts() public {
        vm.expectRevert(abi.encodeWithSelector(AtlasRegistry.UnknownRelease.selector, KEY));
        registry.get(KEY);
    }

    function testEmptyCommitmentReverts() public {
        vm.expectRevert(AtlasRegistry.EmptyCommitment.selector);
        registry.publish(KEY, bytes32(0), MANIFEST, ROOT, bytes32(0), SIG);
    }

    function testFuzzPublish(bytes32 key, bytes32 model) public {
        vm.assume(key != bytes32(0) && model != bytes32(0));
        registry.publish(key, model, MANIFEST, ROOT, bytes32(0), SIG);
        assertTrue(registry.known(key));
        assertEq(registry.get(key).modelCommitment, model);
    }
}
